"""Tests for the key tables of tools/cdp.py (pure functions, no browser). Run:  python -I -B -X utf8 tests/test_cdp_keys.py

The expected codes are the Windows virtual-key codes from the Windows header winuser.h (VK_OEM_PERIOD 0xBE and so on), written out by hand here; none of them is
taken from the table under test. The mistake this guards against: virtual_key() used to answer ord(key) for every one-character key, so Page.key(".") sent the
code 46, which is Delete, and deleted a character instead of typing a period (found while writing tools/selftest_clap.py).
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402

VK_DELETE, VK_INSERT, VK_SNAPSHOT, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 46, 45, 44, 37, 38, 39, 40


class VirtualKeys(unittest.TestCase):
    def test_letters_and_digits_are_their_own_code(self):
        self.assertEqual(cdp.virtual_key("a"), 65)
        self.assertEqual(cdp.virtual_key("A"), 65)
        self.assertEqual(cdp.virtual_key("s"), 83)
        self.assertEqual(cdp.virtual_key("z"), 90)
        self.assertEqual(cdp.virtual_key("0"), 48)
        self.assertEqual(cdp.virtual_key("9"), 57)

    def test_punctuation_has_the_code_of_its_own_key_and_not_that_of_another_key(self):
        for key, want in {".": 0xBE, ",": 0xBC, "-": 0xBD, "=": 0xBB, ";": 0xBA, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}.items():
            self.assertEqual(cdp.virtual_key(key), want, key)
        self.assertNotEqual(cdp.virtual_key("."), VK_DELETE)
        self.assertNotEqual(cdp.virtual_key("-"), VK_INSERT)
        self.assertNotEqual(cdp.virtual_key(","), VK_SNAPSHOT)

    def test_shifted_characters_have_the_code_of_the_key_that_makes_them(self):
        for key, want in {":": 0xBA, "+": 0xBB, "<": 0xBC, "_": 0xBD, ">": 0xBE, "?": 0xBF, "~": 0xC0, "{": 0xDB, "|": 0xDC, "}": 0xDD, '"': 0xDE,
                          ")": 48, "!": 49, "@": 50, "#": 51, "$": 52, "%": 53, "^": 54, "&": 55, "*": 56, "(": 57}.items():
            self.assertEqual(cdp.virtual_key(key), want, key)
        for key, arrow in {"%": VK_LEFT, "&": VK_UP, "'": VK_RIGHT, "(": VK_DOWN}.items():          # the old answers: ord("%") is the code of ArrowLeft, and so on
            self.assertNotEqual(cdp.virtual_key(key), arrow, key)

    def test_named_keys_are_unchanged(self):
        for key, want in {"Backspace": 8, "Tab": 9, "Enter": 13, "Escape": 27, " ": 32, "PageUp": 33, "PageDown": 34, "End": 35, "Home": 36, "ArrowLeft": 37,
                          "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, "Insert": 45, "Delete": 46}.items():
            self.assertEqual(cdp.virtual_key(key), want, key)

    def test_a_key_the_table_does_not_know_is_zero(self):
        self.assertEqual(cdp.virtual_key("ф"), 0)
        self.assertEqual(cdp.virtual_key("F13"), 0)
        self.assertEqual(cdp.virtual_key(""), 0)


class KeyCodes(unittest.TestCase):
    def test_letters_digits_space_and_named_keys(self):
        self.assertEqual(cdp.key_code("a"), "KeyA")
        self.assertEqual(cdp.key_code("5"), "Digit5")
        self.assertEqual(cdp.key_code(" "), "Space")
        self.assertEqual(cdp.key_code("Enter"), "Enter")
        self.assertEqual(cdp.key_code("."), "")


if __name__ == "__main__":
    unittest.main()
