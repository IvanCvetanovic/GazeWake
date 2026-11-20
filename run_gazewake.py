"""Start GazeWake. A double-click on Start_GazeWake.bat runs this file; it can also be run directly:  python run_gazewake.py [options]"""
import sys

if sys.version_info < (3, 11):
    print("GazeWake needs Python 3.11 or newer; this is Python %d.%d." % sys.version_info[:2])
    print("Install the newest Python from https://www.python.org/downloads/ and tick 'Add python.exe to PATH' in the installer.")
    sys.exit(1)

from pathlib import Path  # noqa: E402

for _stream in (sys.stdout, sys.stderr):                       # a console with an old code page must show '?' for a letter it cannot draw, not stop with an error
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))      # the options -E / -I do not put this folder on the import path
try:
    from gazewake import cli  # noqa: E402
except ImportError as e:
    print("GazeWake's program files are incomplete or damaged (%s). Copy the whole GazeWake folder again." % e)
    sys.exit(1)

def _option(name):
    args = sys.argv[1:]
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


if __name__ == "__main__":
    if "--version" in sys.argv[1:]:
        from gazewake import __version__  # noqa: E402
        print("GazeWake " + __version__)
        sys.exit(0)
    if "--doctor" in sys.argv[1:]:                             # a check of this PC in plain words (gazewake/doctor.py)
        from gazewake import doctor  # noqa: E402
        sys.exit(doctor.run(root=_option("--data-root")))
    sys.exit(cli.main())
