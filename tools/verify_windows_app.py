"""Install the GazeWake Windows installer into a scratch folder, check what it installed, run it, close it, uninstall it, and say what happened.

    python -I -B -X utf8 tools/verify_windows_app.py --installer dist/GazeWake-<version>-Setup.exe [--manifest dist/GazeWake-<version>-files.sha256.txt]
    options: --scratch FOLDER  --keep  --retries N --retry-wait-minutes M  --no-run  --min-free-gb 3  --report FILE  --build

It is a hand-run check, not a test file: tools/run_tests.py and the GitHub workflow never start it (they need no Inno Setup and install nothing). It needs Windows and at least 3 GB of
free memory. It builds nothing unless --build is given (then it runs tools/make_windows_app.py first and stops when that fails).

What it does, in this order, and prints PASS or FAIL for every line:
  1. refuses to start (exit 2) when a GazeWake of this installer is already installed for this user (the uninstall entry of the same application id exists), when the Start-menu
     folder GazeWake or the desktop shortcut GazeWake.lnk already exists, when less memory than --min-free-gb is free (it would overwrite or remove a real install), or when --scratch
     names a folder that holds anything (the scratch folder is removed at the end, so it must not exist yet or be empty);
  2. makes a made-up export (tests/synthetic.py) and a scratch folder whose name has a space and an accented letter;
  3. runs the installer silently into that folder (/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /TASKS=desktopicon /DIR=...);
  4. checks the install folder (no __pycache__, the files list of the build, the uninstall entry, the Start-menu items and the desktop shortcut with their exact target and
     arguments), runs the installed `python.exe -I -B -X utf8 app/run_gazewake.py --version` and `--doctor` with PATH stripped and PYTHON* variables set, and runs
     tools/windows_app/selfcheck.py with the installed python.exe;
  5. starts the shortcut's own target and arguments with a scratch GAZEWAKE_HOME and a made-up export, finds the window called GazeWake, checks that its port listens on
     127.0.0.1 only, sends WM_CLOSE (what Process.CloseMainWindow sends) and expects exit code 0 within a few seconds, the port closed and the notes lock released;
  6. checks that the install folder is still byte for byte what was installed (no cache, nothing written), uninstalls silently, and checks that the program folder, the
     Start-menu folder, the desktop shortcut and the uninstall entry are gone and that the scratch notes folder was kept.
A block by Windows (Smart App Control or an application-control policy stops Setup.exe or unins000.exe from starting) is recorded as BLOCKED with the Code Integrity events (3077, 3033)
when Windows lets this user read them, and is retried after --retry-wait-minutes at most --retries times (default 0: you decide). This tool never switches Smart App Control off or on; if you switch it off by hand for a test, say so next to the result. A
program that is started here has a timeout and is stopped by its process number (never by its name, so other Python programs on the PC are not touched). The programs of Windows that
are used (PowerShell, the one that stops a process) are started by their full path in the Windows folder, never found through PATH or the current folder. At the end a process whose
program file lies in the scratch folder is stopped; this check itself and the programs that started it never are.
Exit code 0 = every check passed, 1 = a check failed, 2 = not run (see the first lines), 3 = Windows blocked the installer or the uninstaller."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import ntpath
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SELFCHECK = HERE / "windows_app" / "selfcheck.py"
RESULTS: list[tuple[str, str, str]] = []          # (PASS / FAIL / BLOCKED / INFO, what, detail)
SCRATCH_NAME = "GazeWake t\u00e9st"                 # a space and an accented letter, written as an escape so that this file stays ASCII


class NotRun(Exception):
    """The verification could not start; the message says why."""


def load_builder():
    spec = importlib.util.spec_from_file_location("gazewake_make_windows_app_for_verify", HERE / "make_windows_app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def record(kind: str, what: str, detail: str = "") -> bool:
    RESULTS.append((kind, what, detail))
    print(f"{kind:<7} {what}" + (f"  ({detail})" if detail else ""), flush=True)
    return kind == "PASS"


def check(ok: bool, what: str, detail: str = "") -> bool:
    return record("PASS" if ok else "FAIL", what, detail)


# ------------------------------------------------------------------------------------------------------------------------------ pure helpers (tests/test_windows_app.py runs these)
def parse_manifest(text: str) -> dict[str, str]:
    """The '<sha256>  <path>' lines of GazeWake-<version>-files.sha256.txt as {path: sha256}."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        digest, _sep, path = line.partition("  ")
        if len(digest) != 64 or not path:
            raise ValueError(f"not a line of a files list: {line[:40]!r}")
        out[path] = digest
    return out


def stripped_env(home: Path, system_root: str | None = None) -> dict[str, str]:
    """The environment of every program started here: no PATH entry but the Windows folders (so no other Python can be found), PYTHON* variables that point nowhere (so a missing
    isolation would show), and a scratch GAZEWAKE_HOME (so the real notes folder is never touched)."""
    root = system_root or os.environ.get("SystemRoot") or "C:\\Windows"
    return {"SystemRoot": root, "windir": root, "PATH": f"{root}\\System32;{root}", "TEMP": os.environ.get("TEMP", root), "TMP": os.environ.get("TMP", os.environ.get("TEMP", root)),
            "GAZEWAKE_HOME": str(home), "PYTHONHOME": str(home / "no-such-python-home"), "PYTHONPATH": str(home / "no-such-path"), "PYTHONSTARTUP": str(home / "no-such-file.py"),
            "PYTHONUTF8": "0", "PYTHONDONTWRITEBYTECODE": "", "GAZEWAKE_BROWSER": "default"}


def split_arguments(arguments: str) -> list[str]:
    """The arguments of a shortcut as a list (they hold no quotes: -B -X utf8 -m gazewake.desktop)."""
    return [a for a in arguments.split() if a]


def classify_launch_error(err: OSError) -> str:
    """BLOCKED for the errors Windows gives when a policy or Smart App Control refuses to start a file, else OTHER."""
    code = getattr(err, "winerror", None)
    return "BLOCKED" if code in (5, 225, 1260, 1261, 4551) else "OTHER"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hashes(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): sha256_file(p) for p in sorted(folder.rglob("*")) if p.is_file()}


# ------------------------------------------------------------------------------------------------------------------------------ Windows helpers
POWERSHELL_PARTS = ("System32", "WindowsPowerShell", "v1.0", "powershell.exe")
TASKKILL_PARTS = ("System32", "taskkill.exe")


def windows_tool(*parts: str, env: dict | None = None) -> str | None:
    """The full path of a program of Windows itself (below the Windows folder), or None when it is not there. It is never looked for in PATH or in the current folder: Windows searches the
    current folder first, so a stray program of the same name there could be run instead."""
    env = os.environ if env is None else env
    root = Path(env.get("SystemRoot") or "C:/Windows")
    if not root.is_absolute():
        root = Path("C:/Windows")
    found = root.joinpath(*parts)
    return str(found) if found.is_file() else None


def powershell(script: str, env_extra: dict | None = None, timeout: int = 180):
    """Run a PowerShell script that writes JSON to the file named by $env:GW_OUT; returns the parsed JSON (or None, also when Windows PowerShell is not there)."""
    exe = windows_tool(*POWERSHELL_PARTS)
    if exe is None:
        return None
    with tempfile.TemporaryDirectory(prefix="gw_ps_", ignore_cleanup_errors=True) as tmp:
        out = Path(tmp) / "out.json"
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}        # see powershell_env in make_windows_app.py: PowerShell 7 module folders break Windows PowerShell 5.1
        env.update(GW_OUT=str(out), **(env_extra or {}))
        try:
            r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0 or not out.is_file():
            return None
        text = out.read_text(encoding="utf-8").strip()
        return json.loads(text) if text else None


def known_folders() -> dict | None:
    return powershell("$d = [Environment]::GetFolderPath('Desktop'); $p = [Environment]::GetFolderPath('Programs'); "
                      "$j = ConvertTo-Json -InputObject @{ Desktop = $d; Programs = $p } -Compress; "
                      "[IO.File]::WriteAllText($env:GW_OUT, $j, (New-Object Text.UTF8Encoding($false)))")


def read_shortcuts(paths: list[Path]) -> list[dict]:
    """Target, arguments, working folder, icon and application id of each .lnk (WScript.Shell and the shell's property store)."""
    script = ("$sh = New-Object -ComObject WScript.Shell; $app = New-Object -ComObject Shell.Application; $list = [IO.File]::ReadAllLines($env:GW_LIST, [Text.Encoding]::UTF8); $o = @();"
              "foreach ($f in $list) { $l = $sh.CreateShortcut($f); $dir = $app.NameSpace((Split-Path $f -Parent)); $item = $dir.ParseName((Split-Path $f -Leaf)); "
              "$id = ''; try { $id = [string]$item.ExtendedProperty('System.AppUserModel.ID') } catch {} "
              "$o += [pscustomobject]@{ Path = $f; Target = $l.TargetPath; Arguments = $l.Arguments; WorkingDirectory = $l.WorkingDirectory; Icon = $l.IconLocation; AppId = $id } } "
              "$j = ConvertTo-Json -InputObject @($o) -Compress; [IO.File]::WriteAllText($env:GW_OUT, $j, (New-Object Text.UTF8Encoding($false)))")
    with tempfile.TemporaryDirectory(prefix="gw_lnk_", ignore_cleanup_errors=True) as tmp:
        listing = Path(tmp) / "list.txt"
        listing.write_text("\n".join(str(p) for p in paths) + "\n", encoding="utf-8")
        return powershell(script, {"GW_LIST": str(listing)}) or []


def registry_values(subkey: str) -> dict | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            out, i = {}, 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, i)
                except OSError:
                    return out
                out[name] = value
                i += 1
    except OSError:
        return None


def smart_app_control_state() -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\CI\Policy") as key:
            value, _kind = winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")
        return {0: "off", 1: "on (enforcing)", 2: "evaluation"}.get(value, f"unknown ({value})")
    except OSError:
        return "not readable"


def code_integrity_events(since_seconds: int = 300) -> str:
    out = powershell("$t = (Get-Date).AddSeconds(-" + str(int(since_seconds)) + "); $e = @(Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-CodeIntegrity/Operational'; Id = 3077, 3033; StartTime = $t } "
                     "-ErrorAction SilentlyContinue | Select-Object -First 5 | ForEach-Object { [string]$_.Id + ' ' + ($_.Message -split \"`n\")[0] }); "
                     "$j = ConvertTo-Json -InputObject @($e) -Compress; [IO.File]::WriteAllText($env:GW_OUT, $j, (New-Object Text.UTF8Encoding($false)))", timeout=60)
    return "; ".join(out) if out else "no Code Integrity event 3077/3033 was found (or this user cannot read that log)"


PROCESS_TABLE_SCRIPT = ("$o = @(Get-CimInstance Win32_Process | ForEach-Object { [pscustomobject]@{ Pid = [int]$_.ProcessId; Parent = [int]$_.ParentProcessId; Name = [string]$_.Name; "
                        "Exe = [string]$_.ExecutablePath } }); "
                        "$j = ConvertTo-Json -InputObject @($o) -Compress; [IO.File]::WriteAllText($env:GW_OUT, $j, (New-Object Text.UTF8Encoding($false)))")


def own_process_chain(table: list[dict], pid: int) -> set[int]:
    """`pid` and its parent, grandparent and so on (by the table of running processes): the program that runs this check and the shell that started it. Never stopped."""
    parent_of: dict[int, int] = {}
    for row in table:
        try:
            parent_of[int(row["Pid"])] = int(row.get("Parent") or 0)
        except (KeyError, TypeError, ValueError):
            continue
    chain, current = {pid}, pid
    while True:
        up = parent_of.get(current, 0)
        if not up or up in chain:                         # the top, or a loop (process numbers are reused)
            return chain
        chain.add(up)
        current = up


def select_processes_under(table: list[dict], folder: Path | str, protected: Iterable[int] = ()) -> list[dict]:
    """Of a table of processes (Pid, Parent, Name, Exe), those whose PROGRAM FILE lies inside `folder` (case does not matter; the folder's own name must end at a separator, so a sibling
    folder with a longer name does not count), except the numbers in `protected`. The command line is not looked at: this check's own command line names the scratch folder too."""
    base = ntpath.normcase(ntpath.normpath(str(folder))).rstrip("\\")
    if not base:
        return []
    keep = set(protected)
    out: list[dict] = []
    for row in table:
        try:
            pid = int(row["Pid"])
        except (KeyError, TypeError, ValueError):
            continue
        exe = str(row.get("Exe") or "")
        if pid in keep or not exe:
            continue
        if ntpath.normcase(ntpath.normpath(exe)).startswith(base + "\\"):
            out.append({"Pid": pid, "Name": str(row.get("Name") or "")})
    return out


def processes_under(folder: Path) -> list[dict]:
    """Processes whose program file lies inside `folder` (by process number, never by name), without this check and the programs that started it."""
    table = powershell(PROCESS_TABLE_SCRIPT) or []
    if isinstance(table, dict):
        table = [table]
    return select_processes_under(table, folder, own_process_chain(table, os.getpid()) | {os.getppid()})


def listening_addresses(pid: int) -> list[tuple[str, int]]:
    script = ("$o = @(Get-NetTCPConnection -State Listen -OwningProcess " + str(int(pid)) + " -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ Address = [string]$_.LocalAddress; Port = [int]$_.LocalPort } }); "
              "$j = ConvertTo-Json -InputObject @($o) -Compress; [IO.File]::WriteAllText($env:GW_OUT, $j, (New-Object Text.UTF8Encoding($false)))")
    return [(d["Address"], d["Port"]) for d in (powershell(script) or [])]


def find_window(pid: int, title: str, cls: str):
    """The handle of a top-level window of process `pid` with this title and Windows class, or None."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            name, klass = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, name, 256)
            user32.GetClassNameW(hwnd, klass, 256)
            if name.value == title and klass.value == cls:
                found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def post_close(hwnd) -> None:
    import ctypes
    ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)           # WM_CLOSE: what Process.CloseMainWindow() sends


def port_open(port: int) -> bool:
    import socket
    s = socket.socket()
    s.settimeout(2)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def http_status(port: int, path: str = "/") -> int | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return None


def kill_pid(pid: int) -> None:
    """Stop one process and its children by number, with the taskkill.exe of the Windows folder. Without it only that one process is ended (TerminateProcess). Never raises: it runs in finally blocks."""
    exe = windows_tool(*TASKKILL_PARTS)
    try:
        if exe is None:
            os.kill(pid, signal.SIGTERM)
        else:
            subprocess.run([exe, "/PID", str(pid), "/T", "/F"], capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def run_program(cmd: list[str], env: dict, timeout: int, cwd: Path | None = None) -> tuple[int | None, str]:
    """Run a console program with a timeout (stopped by its process number); (exit code or None, its output). A launch error comes back as (None, 'BLOCKED: ...' / 'ERROR: ...')."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, cwd=cwd)
    except OSError as e:
        return None, f"{classify_launch_error(e)}: {e.__class__.__name__} {getattr(e, 'winerror', '')}"
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_pid(p.pid)
        out, _ = p.communicate()
        return None, "timeout: " + out.decode("utf-8", "replace")[-400:]
    return p.returncode, out.decode("utf-8", "replace")


# ------------------------------------------------------------------------------------------------------------------------------ the steps
class Context:
    def __init__(self, builder, args, scratch: Path):
        self.b, self.args, self.scratch = builder, args, scratch
        self.install = scratch / SCRATCH_NAME
        self.export = scratch / "data" / "made-up-walk.zip"
        self.home_run = scratch / "home_run"
        self.home_check = scratch / "home_check"
        self.folders: dict = {}
        self.blocked = False


def make_export(ctx: Context) -> None:
    ctx.home_run.mkdir(parents=True, exist_ok=True)
    (ctx.home_run / "keep-me.txt").write_text("a made-up file in the scratch notes folder: the uninstaller must leave it alone\n", encoding="utf-8")
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        import synthetic
        ctx.export.parent.mkdir(parents=True, exist_ok=True)
        synthetic.build_export_zip(ctx.export, seconds=8, deflate=False)
    finally:
        sys.path.remove(str(ROOT / "tests"))
    check(ctx.export.is_file(), "a made-up export was built for the run", f"{ctx.export.stat().st_size} bytes")


def run_installer(ctx: Context) -> bool:
    setup = Path(ctx.args.installer).resolve()
    log = ctx.scratch / "setup.log"
    cmd = [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/TASKS=desktopicon", f"/DIR={ctx.install}", f"/LOG={log}"]
    attempts = ctx.args.retries + 1
    for attempt in range(1, attempts + 1):
        started = time.time()
        try:
            r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=900)
            rc, blocked, why = r.returncode, False, ""
        except OSError as e:
            rc, blocked, why = None, classify_launch_error(e) == "BLOCKED", f"{e.__class__.__name__} winerror {getattr(e, 'winerror', None)}"
        except subprocess.TimeoutExpired:
            rc, blocked, why = None, False, "timeout after 900 seconds"
        if rc == 0 and (ctx.install / "python" / "pythonw.exe").exists():
            return check(True, "the installer ran silently and exited with 0", f"{time.time() - started:.0f} s")
        if blocked:
            record("BLOCKED", f"Windows did not start the installer (attempt {attempt} of {attempts})", why + "; " + code_integrity_events() + f"; Smart App Control: {smart_app_control_state()}")
            ctx.blocked = True
            if attempt < attempts:
                print(f"        waiting {ctx.args.retry_wait_minutes} minutes before the next try ...", flush=True)
                time.sleep(ctx.args.retry_wait_minutes * 60)
                continue
            return False
        return check(False, "the installer ran silently and exited with 0", f"exit code {rc}; {why}; log: {log}")
    return False


def check_install_tree(ctx: Context, manifest: dict[str, str] | None) -> dict[str, str]:
    b, root = ctx.b, ctx.install
    for rel in ("python/pythonw.exe", "python/python.exe", f"python/{b.PTH_NAME}", "app/gazewake/__init__.py", "app/run_gazewake.py", f"app/{b.APP_DOC}", b.ICON_NAME, "licenses/python-LICENSE.txt", "unins000.exe"):
        check((root / rel).is_file(), f"installed: {rel}")
    check(not list(root.rglob("__pycache__")), "no __pycache__ folder in the install folder")
    installed = tree_hashes(root)
    ours = {k: v for k, v in installed.items() if not k.lower().startswith("unins000.")}
    if manifest is not None:
        extra, missing = sorted(set(ours) - set(manifest)), sorted(set(manifest) - set(ours))
        wrong = sorted(k for k in set(ours) & set(manifest) if ours[k] != manifest[k])
        check(not extra and not missing and not wrong, f"the installed files are exactly the files list of the build ({len(manifest)} files)", f"extra {extra[:3]} missing {missing[:3]} different {wrong[:3]}")
    key = registry_values(b.UNINSTALL_KEY)
    check(key is not None and key.get("DisplayName") == "GazeWake", "the uninstall entry exists for this user", b.UNINSTALL_KEY)
    return installed


def check_shortcuts(ctx: Context) -> list[dict]:
    b = ctx.b
    start = Path(ctx.folders["Programs"]) / "GazeWake"
    wanted = [start / "GazeWake.lnk", start / "GazeWake - choose data folder.lnk", start / "Uninstall GazeWake.lnk", Path(ctx.folders["Desktop"]) / "GazeWake.lnk"]
    for p in wanted:
        check(p.is_file(), f"shortcut exists: {p.parent.name}/{p.name}")
    shortcuts = {Path(s["Path"]).name + "@" + Path(s["Path"]).parent.name: s for s in read_shortcuts([p for p in wanted if p.is_file()])}
    pythonw = str(ctx.install / "python" / "pythonw.exe")
    for p, args in ((wanted[0], b.LAUNCH_ARGS), (wanted[1], b.CHOOSE_ARGS), (wanted[3], b.LAUNCH_ARGS)):
        s = shortcuts.get(p.name + "@" + p.parent.name)
        if s is None:
            continue
        check(s["Target"].lower() == pythonw.lower() and s["Arguments"] == args, f"{p.name}: target pythonw.exe of the install folder, arguments exactly '{args}'", f"{s['Target']} | {s['Arguments']}")
        check(s["WorkingDirectory"].lower() == str(ctx.install).lower(), f"{p.name}: starts in the install folder")
        check(str(ctx.install / b.ICON_NAME).lower() in s["Icon"].lower(), f"{p.name}: icon is {b.ICON_NAME}", s["Icon"])
        if s["AppId"]:
            check(s["AppId"] == b.AUMID, f"{p.name}: application id is {b.AUMID}", s["AppId"])
        else:
            record("INFO", f"{p.name}: the application id could not be read back from the shortcut (the Windows property reader gave nothing)")
    return list(shortcuts.values())


def run_installed_programs(ctx: Context) -> None:
    b = ctx.b
    python = ctx.install / "python" / "python.exe"
    ctx.home_check.mkdir(parents=True, exist_ok=True)
    env = stripped_env(ctx.home_check)
    for flag, needle in (("--version", f"GazeWake {b.release_module().read_version(ROOT)}"), ("--doctor", "GazeWake should work")):
        rc, out = run_program([str(python), "-I", "-B", "-X", "utf8", str(ctx.install / "app" / "run_gazewake.py"), flag], env, 120)
        check(rc == 0 and needle in out, f"run_gazewake.py {flag} with PATH stripped and PYTHON* variables set: exit 0", f"exit {rc}; {out.strip()[-200:]}" if rc != 0 or needle not in out else "")
    rc, out = run_program([str(python), "-I", "-B", "-X", "utf8", str(SELFCHECK), "--export", str(ctx.export), "--expect-python", b.PY_VERSION], env, 300)
    lines = [ln for ln in out.splitlines() if ln.startswith("FAIL")]
    check(rc == 0 and "SELFCHECK_RESULT" in out, "selfcheck.py inside the installed Python passed", f"exit {rc}; " + " | ".join(lines[:4]) if rc != 0 else "")


def run_the_app(ctx: Context, shortcut: dict | None) -> None:
    """Start the shortcut's exact target and arguments, find the window, check the port, close the window, check the end."""
    b = ctx.b
    if shortcut is None:
        check(False, "the app was started from the shortcut's target and arguments", "the shortcut could not be read")
        return
    ctx.home_run.mkdir(parents=True, exist_ok=True)
    env = stripped_env(ctx.home_run)
    cmd = [shortcut["Target"], *split_arguments(shortcut["Arguments"]), "--zip", str(ctx.export), "--no-browser", "--port", "0"]
    try:
        proc = subprocess.Popen(cmd, env=env, cwd=shortcut["WorkingDirectory"] or None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        if classify_launch_error(e) == "BLOCKED":
            record("BLOCKED", "Windows did not start pythonw.exe from the install folder", f"{e.__class__.__name__}; {code_integrity_events()}")
            ctx.blocked = True
        else:
            check(False, "the app was started from the shortcut's target and arguments", e.__class__.__name__)
        return
    try:
        hwnd = None
        deadline = time.time() + 90
        while time.time() < deadline and hwnd is None and proc.poll() is None:
            hwnd = find_window(proc.pid, b.WINDOW_TITLE, b.WINDOW_CLASS)
            time.sleep(0.5)
        if hwnd is None:
            check(False, f"a window called {b.WINDOW_TITLE} appeared", f"the process {'ended with ' + str(proc.poll()) if proc.poll() is not None else 'is still running'} (an error box would wait for a click: it is stopped now)")
            return
        check(True, f"a window called {b.WINDOW_TITLE} (class {b.WINDOW_CLASS}) appeared")
        time.sleep(1.0)
        listening = listening_addresses(proc.pid)
        ports = sorted({p for _a, p in listening})
        check(bool(listening) and all(a in ("127.0.0.1",) for a, _p in listening), "the process listens on 127.0.0.1 only", str(listening))
        port = ports[0] if ports else 0
        if port:
            status = http_status(port, "/")
            check(status in (403, 404), "an address without the secret is refused", str(status))
        notes = ctx.home_run / "annotations"                            # the notes folder of a scratch GAZEWAKE_HOME
        sys.path.insert(0, str(ROOT))
        try:
            from gazewake import annotations
            probe = annotations.InstanceLock(notes)
            got_it = probe.acquire()
            probe.release()
            check((notes / "gazewake.lock").is_file() and not got_it, "the app holds gazewake.lock while it runs (a second GazeWake could not get it)")
        finally:
            sys.path.remove(str(ROOT))
        post_close(hwnd)
        started = time.time()
        try:
            rc = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            check(False, "closing the window (WM_CLOSE) stopped GazeWake", "still running after 30 seconds; it is stopped now")
            return
        check(rc == 0, "closing the window (WM_CLOSE) stopped GazeWake with exit code 0", f"exit {rc} after {time.time() - started:.1f} s")
        check(not port or not port_open(port), "the port is closed after the end")
        sys.path.insert(0, str(ROOT))
        try:
            from gazewake import annotations
            lock = annotations.InstanceLock(notes)
            free = lock.acquire()
            lock.release()
            check(free, "gazewake.lock is released after the end")
        finally:
            sys.path.remove(str(ROOT))
    finally:
        if proc.poll() is None:
            kill_pid(proc.pid)
            proc.wait(timeout=30)


def run_uninstaller(ctx: Context) -> None:
    b = ctx.b
    unins = ctx.install / "unins000.exe"
    if not unins.is_file():
        check(False, "the uninstaller exists")
        return
    try:
        r = subprocess.run([str(unins), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
        rc = r.returncode
    except OSError as e:
        if classify_launch_error(e) == "BLOCKED":
            record("BLOCKED", "Windows did not start the uninstaller", f"{e.__class__.__name__}; {code_integrity_events()}; Smart App Control: {smart_app_control_state()}")
            ctx.blocked = True
        else:
            check(False, "the uninstaller ran", e.__class__.__name__)
        return
    except subprocess.TimeoutExpired:
        check(False, "the uninstaller ran silently", "timeout after 300 seconds")
        return
    deadline = time.time() + 120
    while time.time() < deadline and (ctx.install.exists() and any(ctx.install.iterdir())):          # Inno's uninstaller hands over to a temporary copy of itself
        time.sleep(1)
    check(rc == 0, "the uninstaller ran silently and exited with 0", f"exit {rc}")
    left = [p.name for p in ctx.install.iterdir()] if ctx.install.exists() else []
    check(not left, "the program folder is gone", f"left: {left[:5]}")
    check(not (Path(ctx.folders["Programs"]) / "GazeWake").exists(), "the Start-menu folder GazeWake is gone")
    check(not (Path(ctx.folders["Desktop"]) / "GazeWake.lnk").exists(), "the desktop shortcut is gone")
    check(registry_values(b.UNINSTALL_KEY) is None, "the uninstall entry is gone", b.UNINSTALL_KEY)
    check((ctx.home_run / "keep-me.txt").is_file(), "the scratch notes folder (GAZEWAKE_HOME) was kept, with what was in it")


def check_scratch_folder(folder: Path) -> None:
    """The scratch folder is removed at the end (unless --keep), so --scratch only accepts a folder that does not exist yet or is empty: nothing that was there before is ever deleted.
    Raises NotRun."""
    try:
        unusable = folder.exists() and (not folder.is_dir() or any(folder.iterdir()))
    except OSError:
        unusable = True
    if unusable:
        raise NotRun(f"The scratch folder {folder} is not empty (or is not a folder, or cannot be read). This check installs into it and removes it at the end, so it only takes a folder that "
                     "does not exist yet or is empty. Give another --scratch, or leave the option out (then a new folder in the temp folder is used).")


def preconditions(builder, args) -> dict:
    if os.name != "nt":
        raise NotRun("This check needs Windows.")
    installer = Path(args.installer)
    if not installer.is_file():
        raise NotRun(f"The installer {installer} does not exist. Build it first (python -I -B -X utf8 tools/make_windows_app.py) or give --installer.")
    free = builder.Tools().free_gb()
    if args.min_free_gb and free is not None and free < args.min_free_gb:
        raise NotRun(f"Only {free:.1f} GB of memory is free; at least {args.min_free_gb:g} GB are needed. Close other programs and try again.")
    if registry_values(builder.UNINSTALL_KEY) is not None:
        raise NotRun(f"GazeWake is already installed for this user (HKEY_CURRENT_USER\\{builder.UNINSTALL_KEY} exists). This check would overwrite and then remove it. Uninstall it first.")
    folders = known_folders()
    if not folders:
        raise NotRun("Windows PowerShell could not tell where the Start menu and the desktop are.")
    if (Path(folders["Programs"]) / "GazeWake").exists():
        raise NotRun("A Start-menu folder called GazeWake already exists; this check would remove it. Remove it by hand first.")
    if (Path(folders["Desktop"]) / "GazeWake.lnk").exists():
        raise NotRun("A desktop shortcut called GazeWake already exists; this check would remove it. Remove it by hand first.")
    return folders


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install, run and uninstall the GazeWake installer in a scratch folder and check what happened.")
    ap.add_argument("--installer", help="the Setup.exe to check (default: dist/GazeWake-<version>-Setup.exe)")
    ap.add_argument("--manifest", help="the files list of the build (default: next to the installer)")
    ap.add_argument("--scratch", type=Path, help="a folder for the scratch install and notes (default: a new folder in the temp folder)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder at the end")
    ap.add_argument("--retries", type=int, default=0, help="how often to try the installer again when Windows blocks it (default 0)")
    ap.add_argument("--retry-wait-minutes", type=float, default=12.0, help="minutes to wait before such a retry (default 12)")
    ap.add_argument("--no-run", action="store_true", help="install, look, uninstall; do not run any installed program (for a test installer that holds no real Python)")
    ap.add_argument("--min-free-gb", type=float, default=3.0, help="stop when less memory than this is free (default 3; 0 = no check)")
    ap.add_argument("--report", type=Path, help="also write the result lines to this file")
    ap.add_argument("--build", action="store_true", help="run tools/make_windows_app.py first")
    args = ap.parse_args(argv)
    if args.scratch:
        args.scratch = args.scratch.resolve()                       # an absolute path: Setup, the process list and the messages all name the same folder
        try:
            check_scratch_folder(args.scratch)                      # before anything else (also before --build): nothing is created or removed in a folder that holds something
        except NotRun as e:
            print(f"NOT RUN: {e}", file=sys.stderr)
            return 2
    builder = load_builder()
    release = builder.release_module()
    if args.build:
        rc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "make_windows_app.py")], cwd=ROOT).returncode
        if rc != 0:
            print("The build failed, so nothing is checked.", file=sys.stderr)
            return 2
    version = release.read_version(ROOT)
    args.installer = args.installer or str(ROOT / "dist" / builder.SETUP_NAME.format(version=version))
    manifest_path = Path(args.manifest) if args.manifest else Path(args.installer).with_name(f"GazeWake-{version}-files.sha256.txt")
    try:
        ctx_folders = preconditions(builder, args)
    except NotRun as e:
        print(f"NOT RUN: {e}", file=sys.stderr)
        return 2
    manifest = parse_manifest(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    if manifest is None:
        print(f"INFO    no files list found at {manifest_path}: the installed files are not compared with the build")
    scratch = args.scratch if args.scratch else Path(tempfile.mkdtemp(prefix="gw_verify_"))      # a --scratch folder is new or empty (checked above), so removing it at the end loses nothing
    scratch.mkdir(parents=True, exist_ok=True)
    ctx = Context(builder, args, scratch)
    ctx.folders = ctx_folders
    print(f"Installer: {args.installer}\nScratch:   {scratch}\nSmart App Control: {smart_app_control_state()}\n", flush=True)
    installed_ok = False
    try:
        make_export(ctx)
        installed_ok = run_installer(ctx)
        if installed_ok:
            before = check_install_tree(ctx, manifest)
            shortcuts = check_shortcuts(ctx)
            if not args.no_run:
                run_installed_programs(ctx)
                run_the_app(ctx, next((s for s in shortcuts if Path(s["Path"]).name == "GazeWake.lnk" and Path(s["Path"]).parent.name == "GazeWake"), None))
                after = tree_hashes(ctx.install)
                check(after == before, "the install folder is byte for byte what was installed after the runs (no cache, nothing written)")
                check(not list(ctx.install.rglob("__pycache__")), "still no __pycache__ folder after the runs")
    finally:
        if installed_ok or (ctx.install / "unins000.exe").exists():
            run_uninstaller(ctx)
        leftovers = processes_under(scratch)
        for proc in leftovers:
            kill_pid(int(proc["Pid"]))
        check(not leftovers, "no process from the scratch folder is left running", ", ".join(f"{p['Name']} {p['Pid']}" for p in leftovers))
        if not args.keep:
            shutil.rmtree(scratch, ignore_errors=True)
    failed = [r for r in RESULTS if r[0] == "FAIL"]
    blocked = [r for r in RESULTS if r[0] == "BLOCKED"]
    summary = f"\n{sum(1 for r in RESULTS if r[0] == 'PASS')} passed, {len(failed)} failed, {len(blocked)} blocked by Windows."
    print(summary)
    if args.report:
        args.report.write_text("\n".join(f"{k}\t{w}\t{d}" for k, w, d in RESULTS) + "\n" + summary + "\n", encoding="utf-8")
    if blocked:
        return 3
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
