> **Do not attach or paste real data**: no recordings or exports, no screenshots or screen recordings of real video or of a real walk, no real identifiers, coordinates or names, no file path that contains your user name. Test data is made up (see CONTRIBUTING.md).

## What this changes and why


## How it was tested

- [ ] `python -I -B -X utf8 tools/run_tests.py` (or the test files that cover the change) passes on Python 3.11
- [ ] and on the newest Python I have: 
- [ ] I wrote or changed a test that fails without the change
- [ ] I ran the Edge-based tests (`--browser`) when the change touches the page: yes / no / not needed

## Checklist

- [ ] The data check is switched on (`git config core.hooksPath .githooks`) and passed; I used the marker `synthetic-ok` only on values that I made up
- [ ] No new import outside the Python standard library (`tests/test_stdlib_guard.py` passes) and no new JavaScript library
- [ ] A new file below `gazewake/web/vendor/` is listed in `THIRD_PARTY.md` with its licence and hashes (`tests/test_third_party.py` passes)
- [ ] The documents say only what was verified ("tested on made-up data" is not "works")
- [ ] Text the program builds from data names no emotion, feeling, mood, stress or diagnosis
- [ ] I read CONTRIBUTING.md and CODE_OF_CONDUCT.md
