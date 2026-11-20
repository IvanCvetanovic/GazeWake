"""A minimal stand-in for a Session, used only by the technical video check (tools/selftest_video.py).

The viewer itself works with gazewake.session.Session, which reads every table of an eye-tracker export. The video check needs far less: the
scene video inside the zip, its frame time stamps and the video's own numbers. This class provides exactly that, in the shape the server expects
of a session (rid, label, video, world_json(), neon.video_info, neon.recording_id, neon.store_key_source, neon.start_ns), so the check also works on exports whose
other tables are missing and does not depend on the rest of the data layer. Everything is read on demand; nothing is written or unpacked.
"""
from __future__ import annotations

import csv
import io
import json
import types
import zipfile

from . import mp4probe, zipmember


class VideoCheckError(Exception):
    """The zip lacks a part the video check needs. The message is a plain sentence."""


class VideoCheckSession:
    def __init__(self, rid: str, label: str, zip_path: str):
        self.rid, self.label, self.zip_path = rid, label, str(zip_path)
        self.video = zipmember.locate_stored(self.zip_path, zipmember.find_member(self.zip_path, ".mp4"))
        info = json.loads(self._member("info.json"))
        probe = mp4probe.probe(lambda off, n: zipmember.read_range(self.video, off, n), self.video.size)
        vtrack = next((t for t in probe["tracks"] if t["handler"] == "vide"), {})
        self._world_ns = self._read_world()
        start_ns, recording_id = int(info["start_time"]), str(info.get("recording_id") or "")
        # what the annotation file is named after: the recording id, or (an export without one) a fingerprint of the numbers that tell exports apart
        fingerprint = f"no-recording-id:{start_ns}:{len(self._world_ns)}:{self._world_ns[-1] if self._world_ns else 0}:{self.video.size}"
        self.neon = types.SimpleNamespace(
            start_ns=start_ns, recording_id=recording_id, store_key_source=recording_id or fingerprint,
            video_info={"width": vtrack.get("width"), "height": vtrack.get("height"), "fps": vtrack.get("fps"), "frames": vtrack.get("frames"),
                        "duration_s": probe["duration_s"], "index_before_data": probe["moov_before_mdat"]})

    def _member(self, suffix: str) -> bytes:
        with zipfile.ZipFile(self.zip_path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(suffix)]
            if len(names) != 1:
                raise VideoCheckError(f"This recording has no {suffix} file." if not names else f"This recording has more than one {suffix} file.")
            return zf.read(names[0])

    def _read_world(self) -> list[int]:
        rd = csv.reader(io.TextIOWrapper(io.BytesIO(self._member("world_timestamps.csv")), encoding="utf-8", newline=""))
        header = next(rd)
        col = next(i for i, h in enumerate(header) if h.startswith("timestamp [ns]"))
        return [int(r[col]) for r in rd if r]

    def world_json(self) -> dict:
        """Frame time stamps relative to the recording start (small integers, exact in JavaScript)."""
        start = self.neon.start_ns
        return {"start_ns": str(start), "offsets_ns": [t - start for t in self._world_ns]}


def open_video_check(entry) -> VideoCheckSession:
    """A session factory for GazeWakeServer (takes a library entry)."""
    return VideoCheckSession(entry.rid, entry.label, entry.zip_path)
