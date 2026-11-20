"""Network paths are refused: GazeWake works with recordings on this PC only.

A path such as \\\\host\\share\\walks makes Windows contact that computer as soon as any program looks at it (to list a folder, to open a file,
even to ask whether it exists), and Windows may send the user's sign-in to it. A recording is personal data and a path in a shortcut, in
settings.json or on the command line is easy to get wrong, so every path the user gives is checked here BEFORE anything is done with it: no
os.path.isdir, no resolve(), no sqlite3.connect.

Forms that count as network paths: \\\\host\\share, //host/share, \\\\?\\UNC\\host\\share, //?/UNC/host/share, \\\\.\\UNC\\..., \\??\\UNC\\... (the form in
which Windows reports where a link points) and any other device path that starts with \\\\.\\. A local extended path such as \\\\?\\C:\\folder or
\\\\?\\Volume{...}\\folder (a disk without a drive letter; junctions made by some tools lead there) is fine, and so is a drive letter that the user has connected
to a network share on purpose (that is the user's own setting, not a string that sneaked in).
"""
from __future__ import annotations

import os
import re
import stat

NETWORK_HELP = ("GazeWake only opens recordings, databases and GPS files that are on this PC: Windows would contact the other computer for a network folder, "
                "and recordings are personal data. Copy the files to a drive in this PC and use that copy.")
_LOCAL_VOLUME = r"([A-Za-z]:|Volume\{[0-9A-Fa-f-]+\}|GLOBALROOT\\Device\\HarddiskVolume[0-9]+)(\\|$)"     # a drive letter, a volume GUID, a local disk device
_LOCAL_EXTENDED = re.compile(r"\\\\\?\\" + _LOCAL_VOLUME)          # \\?\C:\folder and \\?\Volume{...}\folder
_NT_LOCAL = re.compile(r"\\\?\?\\" + _LOCAL_VOLUME)                # \??\C:\folder (the form in which Windows stores where a junction leads)


class NetworkPathError(Exception):
    """The message is a plain sentence that says what is wrong and what to do (see NETWORK_HELP)."""


def is_network_path(path) -> bool:
    """True if `path` (str, bytes or path-like) names a computer on the network. Looks at the text only: the file system is never asked."""
    if path is None:
        return False
    try:
        text = os.fsdecode(os.fspath(path))
    except (TypeError, ValueError):
        return False
    s = text.replace("/", "\\")
    if s.startswith("\\??\\"):
        return not _NT_LOCAL.match(s)
    if not s.startswith("\\\\"):
        return False
    return not _LOCAL_EXTENDED.match(s)


def require_local(path, what: str) -> None:
    """Raise NetworkPathError when `path` is a network path, or a link whose target is one. `what` names the thing in the sentence, e.g. 'The data
    folder'. The path text is judged first, so nothing is asked of the file system for a network path."""
    if is_network_path(path):
        raise NetworkPathError(f"{what} is on a network: {os.fsdecode(os.fspath(path))}\n{NETWORK_HELP}")
    if link_points_to_network(path):
        raise NetworkPathError(f"{what} is a link to a folder on a network.\n{NETWORK_HELP}")


def link_points_to_network(path, entry: os.DirEntry | None = None) -> bool:
    """True if `path` is a symbolic link or junction whose target is a network path. Only the link itself is read (lstat + readlink); the target is not
    opened, so Windows does not contact the other computer. `entry` (a DirEntry from os.scandir) saves a system call."""
    try:
        st = entry.stat(follow_symlinks=False) if entry is not None else os.lstat(path)
    except OSError:
        return False
    if not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    try:
        target = os.readlink(path)
    except OSError:                                                # a reparse point that is not a link (for example a cloud-sync placeholder)
        return False
    return is_network_path(target)
