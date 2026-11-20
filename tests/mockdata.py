"""A hand-built MOCK session (all values made up) that follows docs/INTERFACES.md exactly, for developing the front end without real data and for
testing the contract validators. The video is a synthetic clip made by tools/make_synthetic_video.py; its frame times come from the sidecar
<clip>.frames.json. Standard library only.

    m = MockSession(clip_path)           # clip_path = ".../clip90.mp4" next to ".../clip90.frames.json"
    m.session_json(), m.world_json(), m.tracks_json(), m.lanes_json(), m.route_json(), m.gaze_bin()
"""
from __future__ import annotations

import json
import math
import random
import struct
from array import array
from pathlib import Path

T0_NS = 1_780_000_000_000_000_000          # synthetic-ok (a made-up start time)
T0_ISO = "2026-05-28T20:26:40.000Z"
LAT0, LON0 = 46.5000, 7.5000               # a made-up place, far away from any real walk


def _align8(n: int) -> int:
    return (n + 7) // 8 * 8


class MockSession:
    def __init__(self, clip_path: str, rid: str = "00112233445566ff", label: str = "P01 - mock walk"):
        self.clip = Path(clip_path)
        side = json.loads(self.clip.with_suffix(".frames.json").read_text(encoding="utf-8"))
        self.rid, self.label = rid, label
        self.pts_ms = [float(x) for x in side["pts_ms"]]
        self.fps = float(side.get("fps", 30))
        self.width, self.height = 640, 480
        self.duration_ms = self.pts_ms[-1] + 1000.0 / self.fps
        rnd = random.Random(7)

        # ---- gaze, 200 Hz, first sample after 1.9 s (like a real recording), a few blinks
        d = self.duration_ms
        n = int((d - 1900.0) / 5.0)
        self.gaze_t = array("d", (1900.0 + 5.0 * i for i in range(n)))
        self.gaze_x = array("f", (320 + 200 * math.sin(2 * math.pi * t / 7000.0) + rnd.gauss(0, 3) for t in self.gaze_t))
        self.gaze_y = array("f", (240 + 120 * math.sin(2 * math.pi * t / 5000.0 + 1) + rnd.gauss(0, 3) for t in self.gaze_t))
        self.gaze_worn = array("B", (1 for _ in self.gaze_t))
        for k in range(int(d / 1000.0 / 11)):                      # a stretch of 'not worn' now and then
            s = 9000 + k * 11000
            for i, t in enumerate(self.gaze_t):
                if s <= t < s + 600:
                    self.gaze_worn[i] = 0

        # ---- intervals: fixations (about 3 per second), saccades between them, blinks every ~4 s
        fx0, fx1, fx_x, fx_y, fx_dur = array("d"), array("d"), array("d"), array("d"), array("d")
        sc0, sc1, sc_amp = array("d"), array("d"), array("d")
        t = 1950.0
        while t < d - 600:
            dur = rnd.uniform(150, 450)
            fx0.append(t); fx1.append(t + dur); fx_dur.append(dur)
            fx_x.append(rnd.uniform(100, 540)); fx_y.append(rnd.uniform(80, 400))
            sd = rnd.uniform(20, 60)
            sc0.append(t + dur); sc1.append(t + dur + sd); sc_amp.append(rnd.uniform(2, 20))
            t += dur + sd
        bl0, bl1 = array("d"), array("d")
        t = 3000.0
        while t < d - 500:
            bl0.append(t); bl1.append(t + rnd.uniform(100, 250))
            t += rnd.uniform(2500, 5000)
        ev_t = array("d", [0.0, d - 100.0])
        self.lanes = {
            "fixations": ("Eye tracker", "Fixations", fx0, fx1, {"x_px": fx_x, "y_px": fx_y, "duration_ms": fx_dur}),
            "saccades": ("Eye tracker", "Saccades", sc0, sc1, {"amplitude_deg": sc_amp}),
            "blinks": ("Eye tracker", "Blinks", bl0, bl1, {}),
            "events": ("Eye tracker", "Recording events", ev_t, ev_t, {}),
        }

        # ---- tracks: 10-second steps stand in for the real one-minute steps (the clip is only 90 s long); they start before and end after the recording
        def steps(f, start=-20000.0, end=None, dt=10000.0, holes=()):
            end = d + 20000.0 if end is None else end
            ts = [start + dt * i for i in range(int((end - start) / dt) + 1)]
            vs = [None if i in holes else f(t) for i, t in enumerate(ts)]
            return array("d", ts), vs
        hr = lambda t: 70 + 25 * math.sin(t / 40000.0) + 0.5 * t / 1000.0 * 0.1
        self.tracks = {
            "emp_hr_bpm": ("Wristband (Empatica)", "Heart rate", "bpm", "step", 10000.0, "wristband", "one value per minute; aligned to about one minute (inferred)",
                           "Pulse rate of the wristband.", *steps(hr, holes=(3,))),
            "emp_steps": ("Wristband (Empatica)", "Steps", "steps/min", "step", 10000.0, "wristband", "one value per minute; aligned to about one minute (inferred)",
                          "Steps counted by the wristband.", *steps(lambda t: max(0, 80 + 30 * math.sin(t / 15000.0)))),
            "atmo_temp_c": ("Air sensor (Atmotube)", "Air temperature", "degC", "step", 10000.0, "air sensor", "logged in Vienna time, aligned to about one minute (inferred)",
                            "Air temperature measured by the sensor carried on the walk.", *steps(lambda t: 31 + 3.5 * math.exp(-((t - 45000) / 20000.0) ** 2))),
            "atmo_rh_pct": ("Air sensor (Atmotube)", "Relative humidity", "%", "step", 10000.0, "air sensor", "logged in Vienna time, aligned to about one minute (inferred)",
                            "Relative humidity.", *steps(lambda t: 38 - 2.5 * math.exp(-((t - 45000) / 20000.0) ** 2))),
            "ref_tl_c": ("Weather station", "Station air temperature", "degC", "step", 10000.0, "weather station", "one value per minute; aligned to about one minute (inferred)",
                         "Reference temperature from the nearest station.", *steps(lambda t: 29.6 + t / 1e6)),
        }
        gt = array("d", (i * 1000.0 for i in range(int(d / 1000.0))))
        self.tracks["gps_speed_1hz"] = ("Phone GPS", "Walking speed", "m/s", "line", None, "phone GPS", "about 1 second (own clock)", "Speed from the phone GPS.",
                                       gt, [1.2 + 0.4 * math.sin(t / 9000.0) for t in gt])
        pt = array("d", (i * 100.0 for i in range(int(d / 100.0))))
        self.tracks["gaze_pupil_left_mm"] = ("Eye tracker", "Pupil diameter (left)", "mm", "line", None, "eye tracker", "exact (one clock)", "Pupil diameter, left eye.",
                                             pt, [3.2 + 0.6 * math.sin(t / 5000.0) for t in pt])

        # ---- route: 1 Hz circle-ish walk during 12..80 s, a made-up place
        rt = array("d", (12000.0 + 1000.0 * i for i in range(69)))
        self.route = {"t_ms": rt, "lat": [LAT0 + 0.0009 * math.sin((t - 12000) / 68000.0 * 2 * math.pi) for t in rt],
                      "lon": [LON0 + 0.0013 * (math.cos((t - 12000) / 68000.0 * 2 * math.pi) - 1) / 2 for t in rt],
                      "speed_ms": [1.2 + 0.4 * math.sin(t / 9000.0) for t in rt], "hacc_m": [5.0 if i % 7 else None for i in range(len(rt))]}
        self.walk = (12000.0, 80000.0)
        self.annotations = {"version": 1, "revision": 0, "items": [
            {"id": "a1", "lane": "Annotation", "label": "crosses a square", "t0_ms": 20000.0, "t1_ms": 26000.0, "note": "", "created": "2026-05-28T20:30:00Z"},
            {"id": "a2", "lane": "Annotation", "label": "looks at a thermometer", "t0_ms": 41000.0, "t1_ms": None, "note": "made up", "created": "2026-05-28T20:31:00Z"}]}
        self.notes = ["Eye tracker, video, gaze and its events share one clock (exact).",
                      "The wristband and the weather station give one value per minute; they are aligned to about one minute (inferred).",
                      "The air sensor logs Vienna time; it is aligned to about one minute (inferred) and needs time to settle to the outside temperature."]

    # ---- JSON / binary in the shapes of INTERFACES.md
    def gaze_bin(self) -> tuple[dict, bytes]:
        n = len(self.gaze_t)
        cols = [("t_ms", "float64", self.gaze_t, 8), ("x", "float32", self.gaze_x, 4), ("y", "float32", self.gaze_y, 4), ("worn", "uint8", self.gaze_worn, 1)]
        manifest, blob, off = {"n": n, "columns": []}, bytearray(), 0
        for name, dtype, arr, size in cols:
            manifest["columns"].append({"name": name, "dtype": dtype, "offset": off})
            raw = arr.tobytes()
            blob += raw + bytes(_align8(len(raw)) - len(raw))
            off = len(blob)
        return manifest, bytes(blob)

    def session_json(self) -> dict:
        manifest, _ = self.gaze_bin()
        return {"rid": self.rid, "label": self.label, "tz": "Europe/Vienna", "t0_ns": str(T0_NS), "t0_iso": T0_ISO, "duration_ms": self.duration_ms,
                "video": {"url": f"video/{self.rid}.mp4", "width": self.width, "height": self.height, "fps": self.fps, "frames": len(self.pts_ms)},
                "gaze": {"url": f"api/rec/{self.rid}/gaze.bin", "width_px": self.width, "height_px": self.height, "first_ms": self.gaze_t[0], "last_ms": self.gaze_t[-1],
                         "manifest": manifest},
                "tracks": [{"id": k, "group": v[0], "label": v[1], "unit": v[2], "kind": v[3], "dt_ms": v[4], "source": v[5], "align": v[6], "description": v[7], "n": len(v[8])}
                           for k, v in self.tracks.items()],
                "lanes": [{"id": k, "group": v[0], "label": v[1], "n": len(v[2])} for k, v in self.lanes.items()],
                "route": {"n": len(self.route["t_ms"])}, "walk": {"start_ms": self.walk[0], "end_ms": self.walk[1]},
                "annotations": {"revision": self.annotations["revision"]}, "notes": self.notes}

    def world_json(self) -> dict:
        return {"start_ns": str(T0_NS), "offsets_ns": [round(p * 1e6) for p in self.pts_ms]}

    def tracks_json(self) -> dict:
        return {k: {"t_ms": list(v[8]), "v": list(v[9])} for k, v in self.tracks.items()}

    def lanes_json(self) -> dict:
        return {k: {"t0_ms": list(v[2]), "t1_ms": list(v[3]), "extra": {n: list(c) for n, c in v[4].items()}} for k, v in self.lanes.items()}

    def route_json(self) -> dict:
        return {k: list(v) for k, v in self.route.items()}

    def annotations_csv(self) -> bytes:
        rows = ["lane,label,t0_ms,t1_ms,note"] + [f'{a["lane"]},"{a["label"]}",{a["t0_ms"]},{"" if a["t1_ms"] is None else a["t1_ms"]},"{a["note"]}"' for a in self.annotations["items"]]
        return ("﻿" + "\r\n".join(rows) + "\r\n").encode("utf-8")
