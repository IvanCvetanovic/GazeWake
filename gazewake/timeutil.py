"""Time stamps: ISO 8601 text <-> integer nanoseconds since the Unix epoch (UTC), and the clock time in a named time zone.

Time zones come from the ICU library that ships with Windows 10/11 (`icu.dll`, used through ctypes), not from Python's `zoneinfo`: Python for
Windows has no time zone database of its own, and the optional `tzdata` package is not visible in isolated mode (`python -I`). Windows keeps
the zone rules up to date, they cover every IANA name (Europe/Vienna ...) and the night the clocks go back (the repeated hour) is handled.
Only UTC -> local is needed: the offset at a UTC instant is unambiguous. Windows 11 only: there is no other source of zone data.
The one name "UTC" is built in (offset 0, no rules needed), so `--tz UTC` also works on a PC where icu.dll is unusable; every other name needs ICU.
"""
from __future__ import annotations

import ctypes
import datetime as dt
import functools
import os
import re
import threading

__all__ = ["TimeZoneError", "iso_to_ns", "ns_to_iso", "local_text", "utc_offset_s", "validate_tz"]


class TimeZoneError(ValueError):
    """The time zone name is unknown, or this PC cannot supply time zone rules. The message is plain language."""


_EPOCH = dt.datetime(1970, 1, 1)
_EPOCH_ORDINAL = _EPOCH.toordinal()
_NS = 1_000_000_000
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2}):(\d{2})(?:[.,](\d+))?([Zz]|[+-]\d{2}(?::?\d{2})?)?$")


def iso_to_ns(s: str, *, assume_utc: bool = False) -> int:
    """'2026-08-11T09:45:01.25Z' or '...+02:00' (also '+0200', '+02') -> integer nanoseconds since the epoch, exact (no floats).
    A time without a zone designator is refused (ValueError) unless `assume_utc` is true. More than 9 fractional digits are truncated."""
    m = _ISO.match(s.strip()) if isinstance(s, str) else None
    if m is None:
        raise ValueError("not an ISO 8601 date and time (expected like 2026-08-11T09:45:01Z)")
    year, month, day, hour, minute, second = (int(g) for g in m.group(1, 2, 3, 4, 5, 6))
    if hour > 23 or minute > 59 or second > 59:
        raise ValueError("the time of day is out of range")
    days = dt.date(year, month, day).toordinal() - _EPOCH_ORDINAL          # ValueError for 30 February and the like
    frac = int((m.group(7) or "0")[:9].ljust(9, "0"))
    zone = m.group(8)
    if zone is None and not assume_utc:
        raise ValueError("the time has no time zone (add Z or +hh:mm)")
    offset_s = 0
    if zone is not None and zone not in ("Z", "z"):
        digits = zone[1:].replace(":", "")
        offset_s = (int(digits[:2]) * 60 + int(digits[2:4] or 0)) * 60
        if zone[0] == "-":
            offset_s = -offset_s
    return (((days * 24 + hour) * 60 + minute) * 60 + second - offset_s) * _NS + frac


def ns_to_iso(ns: int, *, precision: str = "ms") -> str:
    """Nanoseconds -> '2026-08-11T09:45:01.250Z' (UTC). Milliseconds are cut off, never rounded (so '.1000' cannot happen).
    precision='s' gives '2026-08-11T09:45:01Z'."""
    secs, milli = divmod(ns // 1_000_000, 1000)
    d = _EPOCH + dt.timedelta(seconds=secs)
    text = f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}:{d.second:02d}"
    return text + (f".{milli:03d}Z" if precision == "ms" else "Z")


# ---------------------------------------------------------------- time zones (ICU)
_UCAL_ZONE_OFFSET, _UCAL_DST_OFFSET, _UCAL_GREGORIAN = 15, 16, 1
_icu_lock = threading.Lock()
_icu = None


def _load_icu():
    """The Windows ICU library with its functions declared (a missing declaration would truncate pointers on 64-bit Windows). A library that is
    missing, cannot be loaded, or lacks one of the functions gives the plain TimeZoneError of `_unavailable()`."""
    global _icu
    with _icu_lock:
        if _icu is None:
            c = ctypes
            try:
                lib = c.WinDLL(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icu.dll"))
                status_p = c.POINTER(c.c_int32)
                lib.ucal_open.restype = c.c_void_p
                lib.ucal_open.argtypes = [c.c_wchar_p, c.c_int32, c.c_char_p, c.c_int32, status_p]
                lib.ucal_close.restype = None
                lib.ucal_close.argtypes = [c.c_void_p]
                lib.ucal_setMillis.restype = None
                lib.ucal_setMillis.argtypes = [c.c_void_p, c.c_double, status_p]
                lib.ucal_get.restype = c.c_int32
                lib.ucal_get.argtypes = [c.c_void_p, c.c_int32, status_p]
                lib.ucal_getCanonicalTimeZoneID.restype = c.c_int32
                lib.ucal_getCanonicalTimeZoneID.argtypes = [c.c_wchar_p, c.c_int32, c.c_wchar_p, c.c_int32, c.POINTER(c.c_int8), status_p]
            except (OSError, AttributeError) as e:                  # AttributeError: a function the library does not export
                raise _unavailable() from e
            _icu = lib
        return _icu


# The one zone that needs no rules: it never changes its offset. It works on a PC where icu.dll is unusable ('--tz UTC'). Every other name needs ICU.
_BUILT_IN_ZONE = "UTC"


def _unavailable() -> TimeZoneError:
    return TimeZoneError("This PC offers no time zone rules that GazeWake can use (the Windows library icu.dll could not be loaded). "
                         "Update Windows, or start GazeWake with the time zone UTC: GazeWake then shows clock times in UTC (not local time) "
                         "and needs no time zone rules.")


def validate_tz(tz: str) -> str:
    """Returns `tz` unchanged when it is an IANA zone name known to this PC (like 'Europe/Vienna'); else raises TimeZoneError.
    ICU would silently treat an unknown name as UTC, which would show wrong clock times, so every name is checked first. The name 'UTC' is built in:
    it is accepted even when icu.dll cannot be used."""
    if not isinstance(tz, str):
        raise TimeZoneError("The time zone must be a name like Europe/Vienna.")
    if tz == _BUILT_IN_ZONE:
        return tz
    _check_zone(tz)
    return tz


@functools.lru_cache(maxsize=64)
def _check_zone(tz: str) -> None:
    plain = TimeZoneError(f"The time zone '{tz[:40]}' is not known. Use a name like Europe/Vienna, Europe/Berlin or UTC.")
    if not tz or len(tz) > 64 or not re.fullmatch(r"[A-Za-z0-9_+\-/]+", tz):          # ICU reads a C string: a NUL would silently cut the name
        raise plain
    try:
        lib = _load_icu()                                       # raises the plain TimeZoneError itself when the library is unusable
        out = ctypes.create_unicode_buffer(128)
        is_system, status = ctypes.c_int8(0), ctypes.c_int32(0)
        n = lib.ucal_getCanonicalTimeZoneID(tz, -1, out, 128, ctypes.byref(is_system), ctypes.byref(status))
    except OSError as e:
        raise _unavailable() from e
    if status.value > 0 or n <= 0 or not is_system.value:       # custom ids such as 'GMT+01:00' are not named zones
        raise plain


def utc_offset_s(ns: int, tz: str) -> int:
    """Seconds to add to UTC to get the clock time in zone `tz` at the instant `ns` (winter in Vienna: 3600, summer: 7200)."""
    validate_tz(tz)
    if tz == _BUILT_IN_ZONE:
        return 0
    lib = _load_icu()
    status = ctypes.c_int32(0)
    cal = lib.ucal_open(tz, -1, b"en_US", _UCAL_GREGORIAN, ctypes.byref(status))     # one calendar per call: ICU calendars are not thread-safe
    if status.value > 0 or not cal:
        raise _unavailable()
    try:
        lib.ucal_setMillis(cal, ctypes.c_double(float(ns // 1_000_000)), ctypes.byref(status))
        zone_ms = lib.ucal_get(cal, _UCAL_ZONE_OFFSET, ctypes.byref(status))
        dst_ms = lib.ucal_get(cal, _UCAL_DST_OFFSET, ctypes.byref(status))
        if status.value > 0:
            raise _unavailable()
    finally:
        lib.ucal_close(cal)
    return (zone_ms + dst_ms) // 1000


def local_text(ns: int, tz: str) -> str:
    """The clock time in zone `tz` as ISO 8601 with its UTC offset: '2026-10-25T02:30:00+01:00'. The offset tells apart the two equal wall-clock
    hours of the night the clocks go back (02:30+02:00 and 02:30+01:00). Milliseconds are added only when not zero ('...:00.250+02:00')."""
    off = utc_offset_s(ns, tz)
    secs, milli = divmod(ns // 1_000_000, 1000)
    d = _EPOCH + dt.timedelta(seconds=secs + off)
    hh, mm = divmod(abs(off) // 60, 60)
    frac = f".{milli:03d}" if milli else ""
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}:{d.second:02d}{frac}{'-' if off < 0 else '+'}{hh:02d}:{mm:02d}"
