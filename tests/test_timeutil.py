"""Tests of gazewake/timeutil.py (time stamps and time zones). Synthetic values only.
Run:  python -I -B -X utf8 tests/test_timeutil.py"""
import datetime as dt
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from gazewake import timeutil  # noqa: E402

NS = 1_000_000_000
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def utc_ns(y, mo, d, h=0, mi=0, s=0) -> int:
    return int((dt.datetime(y, mo, d, h, mi, s, tzinfo=dt.timezone.utc) - EPOCH).total_seconds()) * NS


def last_sunday(year: int, month: int) -> dt.date:
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1) if month < 12 else dt.date(year, 12, 31)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def eu_offset_s(ns: int) -> int:
    """Independent oracle for Central European time: summer time from the last Sunday of March 01:00 UTC to the last Sunday of October 01:00 UTC."""
    year = (EPOCH + dt.timedelta(seconds=ns // NS)).year
    start, end = last_sunday(year, 3), last_sunday(year, 10)
    t0, t1 = utc_ns(start.year, start.month, start.day, 1), utc_ns(end.year, end.month, end.day, 1)
    return 7200 if t0 <= ns < t1 else 3600


class IsoParsing(unittest.TestCase):
    def test_zone_forms(self):
        base = utc_ns(2026, 8, 11, 9, 45, 1)
        for text, expect in {"2026-08-11T09:45:01Z": base, "2026-08-11T09:45:01z": base, "2026-08-11T11:45:01+02:00": base,
                             "2026-08-11T11:45:01+0200": base, "2026-08-11T11:45:01+02": base, "2026-08-11T05:15:01-04:30": base,
                             "2026-08-11 09:45:01Z": base, "  2026-08-11T09:45:01Z \n": base}.items():
            self.assertEqual(timeutil.iso_to_ns(text), expect, text)

    def test_fractions_are_exact_integers(self):
        base = utc_ns(2026, 8, 11, 9, 45, 1)
        self.assertEqual(timeutil.iso_to_ns("2026-08-11T09:45:01.5Z"), base + 500_000_000)
        self.assertEqual(timeutil.iso_to_ns("2026-08-11T09:45:01,25Z"), base + 250_000_000)
        self.assertEqual(timeutil.iso_to_ns("2026-08-11T09:45:01.123456789Z"), base + 123_456_789)
        self.assertEqual(timeutil.iso_to_ns("2026-08-11T09:45:01.1234567891234Z"), base + 123_456_789)       # extra digits are cut
        self.assertEqual(timeutil.iso_to_ns("2026-08-11T09:45:01.000000001+02:00"), base - 7200 * NS + 1)

    def test_missing_zone_is_refused_unless_asked(self):
        with self.assertRaises(ValueError):
            timeutil.iso_to_ns("2026-08-11T09:45:01")
        self.assertEqual(timeutil.iso_to_ns("2026-08-11T09:45:01", assume_utc=True), utc_ns(2026, 8, 11, 9, 45, 1))

    def test_garbage_is_refused(self):
        for bad in ("", "yesterday", "2026-13-01T00:00:00Z", "2026-02-30T00:00:00Z", "2026-08-11T24:00:00Z", "2026-08-11T09:60:00Z",
                    "2026-08-11T09:45:61Z", "2026-08-11", "2026-08-11T09:45Z", None, 1780000000):
            with self.assertRaises(ValueError, msg=repr(bad)):
                timeutil.iso_to_ns(bad)

    def test_leap_day_and_far_dates(self):
        self.assertEqual(timeutil.iso_to_ns("2028-02-29T00:00:00Z"), utc_ns(2028, 2, 29))
        self.assertEqual(timeutil.iso_to_ns("1970-01-01T00:00:00Z"), 0)
        self.assertEqual(timeutil.iso_to_ns("1969-12-31T23:59:59Z"), -NS)


class IsoFormatting(unittest.TestCase):
    def test_milliseconds_are_cut_not_rounded(self):
        self.assertEqual(timeutil.ns_to_iso(1_999_999), "1970-01-01T00:00:00.001Z")
        self.assertEqual(timeutil.ns_to_iso(999_999_999), "1970-01-01T00:00:00.999Z")        # rounding would give '.1000'
        self.assertEqual(timeutil.ns_to_iso(-1), "1969-12-31T23:59:59.999Z")
        self.assertEqual(timeutil.ns_to_iso(0), "1970-01-01T00:00:00.000Z")

    def test_precision_seconds(self):
        self.assertEqual(timeutil.ns_to_iso(utc_ns(2026, 8, 11, 9, 45) + 999_000_000, precision="s"), "2026-08-11T09:45:00Z")

    def test_round_trip(self):
        for ns in (0, utc_ns(2026, 5, 28, 20, 26, 40), utc_ns(2026, 10, 25, 0, 59, 59) + 123_000_000):
            self.assertEqual(timeutil.iso_to_ns(timeutil.ns_to_iso(ns)), ns)


class LocalClock(unittest.TestCase):
    def test_summer_and_winter_in_vienna(self):
        self.assertEqual(timeutil.local_text(utc_ns(2026, 8, 11, 9, 45), "Europe/Vienna"), "2026-08-11T11:45:00+02:00")
        self.assertEqual(timeutil.local_text(utc_ns(2026, 1, 15, 9, 45), "Europe/Vienna"), "2026-01-15T10:45:00+01:00")

    def test_other_zones_and_utc(self):
        self.assertEqual(timeutil.local_text(utc_ns(2026, 8, 11, 9, 45), "UTC"), "2026-08-11T09:45:00+00:00")
        self.assertEqual(timeutil.local_text(utc_ns(2026, 1, 15, 9, 45), "America/New_York"), "2026-01-15T04:45:00-05:00")
        self.assertEqual(timeutil.local_text(utc_ns(2026, 1, 15, 9, 45), "Asia/Kolkata"), "2026-01-15T15:15:00+05:30")

    def test_milliseconds_only_when_not_zero(self):
        self.assertEqual(timeutil.local_text(utc_ns(2026, 8, 11, 9, 45) + 250_000_000, "Europe/Vienna"), "2026-08-11T11:45:00.250+02:00")

    def test_clocks_go_forward_29_march_2026(self):
        self.assertEqual(timeutil.local_text(utc_ns(2026, 3, 29, 0, 59), "Europe/Vienna"), "2026-03-29T01:59:00+01:00")
        self.assertEqual(timeutil.local_text(utc_ns(2026, 3, 29, 1, 0), "Europe/Vienna"), "2026-03-29T03:00:00+02:00")      # 02:xx does not exist

    def test_clocks_go_back_25_october_2026_the_repeated_hour(self):
        self.assertEqual(timeutil.local_text(utc_ns(2026, 10, 25, 0, 30), "Europe/Vienna"), "2026-10-25T02:30:00+02:00")      # first 02:30
        self.assertEqual(timeutil.local_text(utc_ns(2026, 10, 25, 1, 30), "Europe/Vienna"), "2026-10-25T02:30:00+01:00")      # second 02:30
        self.assertEqual(timeutil.local_text(utc_ns(2026, 10, 25, 0, 59, 59), "Europe/Vienna"), "2026-10-25T02:59:59+02:00")
        self.assertEqual(timeutil.local_text(utc_ns(2026, 10, 25, 1, 0), "Europe/Vienna"), "2026-10-25T02:00:00+01:00")
        self.assertEqual(timeutil.local_text(utc_ns(2026, 10, 25, 2, 0), "Europe/Vienna"), "2026-10-25T03:00:00+01:00")

    def test_every_half_hour_of_2026_matches_the_eu_rule(self):
        t = utc_ns(2026, 1, 1)
        end = utc_ns(2027, 1, 1)
        while t < end:
            self.assertEqual(timeutil.utc_offset_s(t, "Europe/Vienna"), eu_offset_s(t), timeutil.ns_to_iso(t))
            t += 1800 * NS

    def test_every_minute_around_both_clock_changes(self):
        for day in ((2026, 3, 29), (2026, 10, 25)):
            t = utc_ns(*day, 0, 0)
            for _ in range(180):
                self.assertEqual(timeutil.utc_offset_s(t, "Europe/Vienna"), eu_offset_s(t), timeutil.ns_to_iso(t))
                t += 60 * NS

    def test_matches_zoneinfo_where_python_has_time_zone_data(self):
        try:
            import zoneinfo
            zi = zoneinfo.ZoneInfo("Europe/Vienna")
        except Exception:                                           # no tzdata in isolated mode on Windows: nothing to compare with
            self.skipTest("Python has no time zone database here")
        t = utc_ns(2026, 1, 1)
        while t < utc_ns(2027, 1, 1):
            expect = int((EPOCH + dt.timedelta(seconds=t // NS)).astimezone(zi).utcoffset().total_seconds())
            self.assertEqual(timeutil.utc_offset_s(t, "Europe/Vienna"), expect, timeutil.ns_to_iso(t))
            t += 1800 * NS


class UnknownZones(unittest.TestCase):
    def test_plain_error_for_unknown_names(self):
        for bad in ("Not/AZone", "Vienna", "europe/vienna", "Europe/Vienna ", "GMT+01:00", "", "x" * 100, None, 5):
            with self.assertRaises(timeutil.TimeZoneError, msg=repr(bad)) as cm:
                timeutil.local_text(0, bad)
            self.assertNotIn("Traceback", str(cm.exception))
            self.assertIn("Europe/Vienna", str(cm.exception))

    def test_validate_returns_the_name(self):
        self.assertEqual(timeutil.validate_tz("Europe/Vienna"), "Europe/Vienna")

    def test_missing_library_gives_a_plain_message(self):
        timeutil._check_zone.cache_clear()
        try:
            with mock.patch.object(timeutil, "_icu", None), mock.patch.object(timeutil.ctypes, "WinDLL", side_effect=OSError("no dll")):
                with self.assertRaises(timeutil.TimeZoneError) as cm:
                    timeutil.validate_tz("Europe/Vienna")
            self.assertIn("icu.dll", str(cm.exception))
            self.assertNotIn("Traceback", str(cm.exception))
        finally:
            timeutil._check_zone.cache_clear()


class Threads(unittest.TestCase):
    def test_eight_threads_get_the_right_offsets(self):
        errors = []

        def work(k):
            try:
                for i in range(400):
                    t = utc_ns(2026, 10, 25, 0, 0) + (i * 37 + k) * 60 * NS
                    if timeutil.utc_offset_s(t, "Europe/Vienna") != eu_offset_s(t):
                        errors.append(t)
            except Exception as e:                                   # pragma: no cover - reported below
                errors.append(repr(e))
        threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
