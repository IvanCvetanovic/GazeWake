"""GPS tracks from a GPX file (iPhone / Apple Health style, GPX 1.0 and 1.1), standard library only.

A GPX file is untrusted XML. Two defences work together: (1) before any parsing the bytes are checked and a file with a DOCTYPE or ENTITY declaration
(the door for "billion laughs" and external-entity tricks), with NUL bytes (UTF-16 / UTF-32 text would hide those words), or with an unusual declared
text encoding is refused; (2) the parser (expat, used directly) has handlers that refuse any DTD again, should the first check ever miss one.
Times are UTC (`Z`); a time with an offset is converted; a time without a zone is taken as UTC (as the study database build does).
Values are read by local element name, so `<speed>` is found directly in the point (GPX 1.0) and inside `<extensions>` (GPX 1.1, iPhone).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from xml.parsers import expat

from . import timeutil

__all__ = ["GpxError", "GpsPoint", "parse_gpx", "parse_gpx_with_warnings"]

MAX_BYTES = 200 * 1024 * 1024
_UNSAFE = re.compile(rb"<!(?:doctype|entity)", re.IGNORECASE)
_DECLARED_ENCODING = re.compile(rb"""^\s*(?:\xef\xbb\xbf)?<\?xml[^>]*?\bencoding\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_ASCII_COMPATIBLE = {"utf-8", "utf8", "us-ascii", "ascii", "iso-8859-1", "latin1", "latin-1", "windows-1252", "cp1252"}


class GpxError(Exception):
    """The GPS file cannot be used. The message is plain language (what is wrong, what to do); it never contains a file path."""


@dataclass(frozen=True)
class GpsPoint:
    t_ns: int                    # UTC, nanoseconds since the epoch
    lat: float
    lon: float
    ele: float = math.nan        # metres
    speed: float = math.nan      # m/s
    course: float = math.nan     # degrees
    hacc: float = math.nan       # horizontal accuracy, metres


def _refuse_unsafe(data: bytes) -> None:
    """Checks on the raw bytes, before anything is parsed."""
    if b"\x00" in data or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise GpxError("This GPS file is saved as UTF-16 or UTF-32 text. GazeWake reads GPX files saved as UTF-8: please export the track again.")
    m = _DECLARED_ENCODING.match(data[:400])
    if m and m.group(1).decode("ascii", "replace").lower() not in _ASCII_COMPATIBLE:
        raise GpxError("This GPS file uses an unusual text encoding. GazeWake reads GPX files saved as UTF-8: please export the track again.")
    if _UNSAFE.search(data):
        raise GpxError("This GPS file contains a DOCTYPE or ENTITY declaration, which a normal GPX file never has. GazeWake refuses to open it "
                       "because such a file can be used to attack a program that reads it.")


def _local(name: str) -> str:
    return name.rsplit(":", 1)[-1]


def _no_dtd(*_args) -> None:
    raise GpxError("This GPS file contains a DOCTYPE or ENTITY declaration, which a normal GPX file never has. GazeWake refuses to open it "
                   "because such a file can be used to attack a program that reads it.")


def _read_points(data: bytes) -> list[dict]:
    """The raw <trkpt> records (strings), in file order."""
    points: list[dict] = []
    state = {"depth": 0, "pt_depth": None, "pt": None, "field": None, "text": [], "root_seen": False}

    def start(name, attrs):
        state["depth"] += 1
        local = _local(name)
        if not state["root_seen"]:
            state["root_seen"] = True
            if local != "gpx":
                raise GpxError("This file is not a GPX track (its first element is not <gpx>). Check that you picked the right file.")
            return
        if state["pt"] is None:
            if local == "trkpt":
                state["pt"], state["pt_depth"] = {"lat": attrs.get("lat"), "lon": attrs.get("lon")}, state["depth"]
            return
        low = local.lower()
        direct = state["depth"] == state["pt_depth"] + 1
        if (low in ("time", "ele") and direct) or low in ("speed", "course", "hacc"):
            state["field"], state["text"] = low, []

    def end(name):
        if state["pt"] is not None:
            if state["depth"] == state["pt_depth"]:
                points.append(state["pt"])
                state["pt"] = None
            elif state["field"] is not None and _local(name).lower() == state["field"]:
                state["pt"].setdefault(state["field"], "".join(state["text"]).strip())
                state["field"] = None
        state["depth"] -= 1

    def chars(text):
        if state["field"] is not None:
            state["text"].append(text)

    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, chars
    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = _no_dtd              # second line of defence
    try:
        parser.Parse(data, True)
    except expat.ExpatError as e:
        raise GpxError(f"This file is not a valid GPX file (the XML is broken near line {e.lineno}). Check that the file is complete, or export the track again.") from None
    return points


def _number(text: str | None) -> float:
    try:
        v = float(text)
    except (TypeError, ValueError):
        return math.nan
    return v if math.isfinite(v) else math.nan


def parse_gpx_with_warnings(data: bytes) -> tuple[list[GpsPoint], list[str]]:
    """(points in file order, warnings). Points without a readable time or position are skipped and counted in a warning (counts only, never values). A
    point exactly at latitude 0, longitude 0 has no position: that is what a phone reports without a fix, and it would add a step of thousands of kilometres."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("parse_gpx needs the file content as bytes")
    data = bytes(data)
    if len(data) > MAX_BYTES:
        raise GpxError("This GPS file is very large (over 200 MB) and is probably not a single walk. Check that you picked the right file.")
    if not data.strip():
        raise GpxError("This GPS file is empty. Check that it was copied completely, or export the track again.")
    _refuse_unsafe(data)
    raw = _read_points(data)
    points, skipped = [], 0
    for r in raw:
        lat, lon = _number(r.get("lat")), _number(r.get("lon"))
        try:
            t = timeutil.iso_to_ns(r["time"], assume_utc=True)
        except (KeyError, ValueError):
            t = None
        if t is None or not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0) or (lat == 0.0 and lon == 0.0):      # NaN fails both range tests; (0, 0) is a phone without a fix
            skipped += 1
            continue
        points.append(GpsPoint(t_ns=t, lat=lat, lon=lon, ele=_number(r.get("ele")), speed=_number(r.get("speed")), course=_number(r.get("course")),
                               hacc=_number(r.get("hacc"))))
    warnings = []
    if skipped:
        warnings.append(f"{skipped} GPS point{'s' if skipped != 1 else ''} had no usable time or position and {'were' if skipped != 1 else 'was'} skipped.")
    if not raw:
        warnings.append("The GPS file contains no track points.")
    return points, warnings


def parse_gpx(data: bytes) -> list[GpsPoint]:
    """GPS points of a GPX file, in file order. Raises GpxError (plain message) for a file that is not usable or not safe."""
    return parse_gpx_with_warnings(data)[0]
