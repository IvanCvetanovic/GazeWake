"""Run every tests/test_*.py, each in its own process (python -I -B -X utf8), and print one line per file.

    python -I -B -X utf8 tools/run_tests.py                  # all tests that need no browser
    python -I -B -X utf8 tools/run_tests.py --browser        # also the tests that start Microsoft Edge
    python -I -B -X utf8 tools/run_tests.py annotations cli  # only files whose name contains one of these words

A browser test is a file whose name contains "browser" or "e2e", or that has the words "needs-browser" in its first 25 lines; it is skipped
unless --browser is given. With --browser the environment variable GAZEWAKE_BROWSER=1 is set for every test file, so a test file that mixes
ordinary and browser tests can switch its browser part on or off by itself.
Every test file runs in a clean environment: a GAZEWAKE_FEATURES set on the developer's PC is dropped (so an optional feature that is switched on there
cannot leak into the tests; so is a GAZEWAKE_GUARD_TREE, which would point the standard-library check at another folder), and GAZEWAKE_HOME points to a new, empty throw-away folder (so neither the developer's own features.txt nor settings.json is
read, and nothing is written to GazeWake's real folder in %LOCALAPPDATA%). A test that needs the switch sets it itself.
Exit code 0 = every test file passed, 1 = at least one failed (or no test file was found).
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def is_browser_test(path: Path) -> bool:
    if "browser" in path.stem.lower() or "e2e" in path.stem.lower():
        return True
    with open(path, encoding="utf-8", errors="replace") as f:
        return any("needs-browser" in line for _, line in zip(range(25), f))


def run_file(path: Path, timeout: int, env: dict) -> tuple[bool, str, float]:
    """(passed, the output of the run, seconds)."""
    started = time.time()
    try:
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, cwd=ROOT, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout} seconds", time.time() - started
    return r.returncode == 0, (r.stderr + "\n" + r.stdout).strip(), time.time() - started


def describe(output: str) -> str:
    """'34 tests' / '34 tests, 1 skipped' from the unittest summary, or ''."""
    ran = re.search(r"^Ran (\d+) tests? in", output, re.MULTILINE)
    skipped = re.search(r"skipped=(\d+)", output)
    if not ran:
        return ""
    return f"{ran.group(1)} tests" + (f", {skipped.group(1)} skipped" if skipped else "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run all tests/test_*.py, each in its own process.")
    ap.add_argument("words", nargs="*", help="only test files whose name contains one of these words")
    ap.add_argument("--browser", action="store_true", help="also run the tests that start Microsoft Edge")
    ap.add_argument("--timeout", type=int, default=600, help="seconds allowed per test file (default 600)")
    ap.add_argument("--tail", type=int, default=15, help="how many output lines to show for a failed file (default 15)")
    ap.add_argument("--tests-dir", type=Path, default=ROOT / "tests", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    files = sorted(p for p in args.tests_dir.glob("test_*.py") if not args.words or any(w.lower() in p.name.lower() for w in args.words))
    if not files:
        print("No test files found.")
        return 1
    env = dict(os.environ)
    env.pop("GAZEWAKE_BROWSER", None)
    env.pop("GAZEWAKE_FEATURES", None)                                  # the developer's own switch must never reach a test
    env.pop("GAZEWAKE_GUARD_TREE", None)                                # nor a folder that the standard-library check was once pointed at (tests/test_stdlib_guard.py)
    env.pop("GAZEWAKE_SELFTEST_WEB", None)                              # nor a copy of the web folder that tools/selftest_aoi.py was once told to serve (a stale copy would be judged instead of the real one)
    if args.browser:
        env["GAZEWAKE_BROWSER"] = "1"
    passed = failed = skipped = 0
    width = max(len(p.name) for p in files)
    for path in files:
        if not args.browser and is_browser_test(path):
            print(f"skipped  {path.name:<{width}}  (needs a browser; use --browser)", flush=True)
            skipped += 1
            continue
        with tempfile.TemporaryDirectory(prefix="gw_home_", ignore_cleanup_errors=True) as home:        # a new, empty GazeWake folder for every test file
            ok, output, seconds = run_file(path, args.timeout, {**env, "GAZEWAKE_HOME": home})
        detail = ", ".join(x for x in (describe(output), f"{seconds:.1f} s") if x)
        if ok:
            print(f"ok       {path.name:<{width}}  ({detail})", flush=True)
            passed += 1
        else:
            print(f"FAILED   {path.name:<{width}}  ({detail})", flush=True)
            print("\n".join("    " + line for line in output.splitlines()[-args.tail:]), flush=True)
            failed += 1
    print(f"\n{len(files)} test files: {passed} ok, {failed} failed" + (f", {skipped} skipped (browser)" if skipped else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
