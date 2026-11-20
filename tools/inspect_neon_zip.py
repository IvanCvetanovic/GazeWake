"""Describe the STRUCTURE of an eye-tracker export zip (Pupil Labs "Timeseries Data + Scene Video"), read-only and in memory.

    python -I -B -X utf8 tools/inspect_neon_zip.py "<path to the .zip>"
    python -I -B -X utf8 tools/inspect_neon_zip.py --audio "<path to the .zip>"

--audio prints only the STRUCTURE OF THE SOUND TRACK of the scene video (the clap search needs it): codec, AAC object type, sample rate, channels, number
of frames, first decode time, the kind of time stamps, chunks, the edit lists of the sound and of the picture, where the first sound frame lies on the picture's
clock, whether the sound ends with the picture, and whether GazeWake can read it (with the plain reason if not). Of the frames' sizes only the smallest, the
median and the largest are shown, never the sequence (it follows the loudness); no sound sample is read. Run it on ONE real recording and look at the lines
"first sound frame" and "edit list": that is what decides whether the clap search can be trusted on real recordings. Everything printed goes through mask().

Without --audio it prints: members (size, stored/deflated), the headers and row counts of the csv tables, sampling rate, how long each table runs, the video's MP4
structure and how the video's duration relates to the world-camera time stamps. It prints NOTHING that identifies a recording or a person, so that
its output may be pasted into a chat, an issue or a note:
  * the zip's file name is not printed at all (it holds the recording id, and a renamed file may carry a participant label);
  * every member name and every text taken from the zip goes through mask(): ids (UUIDs and any run of 8 or more hex characters), local start
    times and dates, and numbers that look like time stamps become <uuid>, <id>, <local start>, <date>, <number>;
  * absolute time stamps (info.json start_time, first/last row of a table) are never printed, only spans, rates and DIFFERENCES between clocks.
Nothing is written anywhere and nothing is unpacked. A path on a network is refused (Windows would contact that computer).
"""
import csv
import io
import json
import re
import statistics
import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the standard isolated mode (-I) does not put the repository on the import path
from gazewake import audio_track, localpath, mp4probe, zipmember  # noqa: E402

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[_T ]\d{2}[-:]\d{2}[-:]\d{2}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
HEX_ID = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{8,}(?![0-9A-Za-z])")
LONG_NUMBER = re.compile(r"\d{12,}")
SHOW_KEYS = re.compile(r"(duration|version|count|rate|fps|width|height)$", re.I)       # measurements; start_time and anything ending in _ns / _s may be absolute times
ABSOLUTE_NS = 10 ** 15                                                                  # a whole number this large is a time stamp, not a measurement


def mask(v):
    """The text with everything that identifies a recording taken out."""
    s = UUID.sub("<uuid>", str(v))
    s = STAMP.sub("<local start>", s)
    s = DATE.sub("<date>", s)
    s = HEX_ID.sub("<id>", s)
    return LONG_NUMBER.sub("<number>", s)


def describe_json(d, indent="    "):
    for k, v in d.items():
        key = mask(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and SHOW_KEYS.search(k) and abs(v) < ABSOLUTE_NS:
            print(f"{indent}{key}: {v}")
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) >= ABSOLUTE_NS:
            print(f"{indent}{key}: <time stamp, not shown>")
        elif isinstance(v, (int, float, bool)) or v is None:
            print(f"{indent}{key}: <{type(v).__name__}>")
        elif isinstance(v, (list, dict)):
            print(f"{indent}{key}: <{type(v).__name__} of {len(v)}>")
        else:
            print(f"{indent}{key}: <text, {len(str(v))} characters{', a uuid' if UUID.fullmatch(str(v)) else ''}>")


def table(zf, name):
    """(header, n_rows, first_row, last_row, sample_rows) without keeping the whole file in memory."""
    with zf.open(name) as raw:
        text = io.TextIOWrapper(raw, encoding="utf-8", newline="")
        rd = csv.reader(text)
        header = next(rd, None)
        n, first, last, sample = 0, None, None, []
        for row in rd:
            if n == 0:
                first = row
            if n < 4000:
                sample.append(row)
            last = row
            n += 1
    return header, n, first, last, sample


def main(path, audio=False):
    if localpath.is_network_path(path):
        sys.exit("This file is on a network. " + localpath.NETWORK_HELP)
    try:
        audio_report(path) if audio else report(path)
    except FileNotFoundError:
        sys.exit("The file was not found.")
    except PermissionError:
        sys.exit("GazeWake may not read this file, or another program is using it.")
    except zipfile.BadZipFile:
        sys.exit("This file is not a readable zip file.")
    except OSError:
        sys.exit("The file could not be read.")
    except (mp4probe.Mp4Error, zipmember.NotStreamable) as e:
        sys.exit("The video inside could not be examined: " + mask(e))
    except (ValueError, KeyError, StopIteration, csv.Error, UnicodeDecodeError):
        sys.exit("The tables inside this zip do not have the structure of an eye-tracker export.")


def report(path):
    print(f"zip: ({Path(path).stat().st_size / 1e6:.0f} MB)")
    info_start = None
    with zipfile.ZipFile(path) as zf:
        print("\nmembers:")
        for i in zf.infolist():
            kind = {0: "stored", 8: "deflated"}.get(i.compress_type, str(i.compress_type))
            print(f"  {mask(i.filename):34s} {i.file_size / 1e6:9.2f} MB  {kind}")
        for jn in ("info.json", "scene_camera.json"):
            full = next((n for n in zf.namelist() if n.endswith("/" + jn) or n == jn), None)
            if full:
                print(f"\n{jn}:")
                doc = json.loads(zf.read(full))
                describe_json(doc)
                if jn == "info.json" and isinstance(doc.get("start_time"), (int, float)):
                    info_start = int(doc["start_time"])
        tables = {}
        for name in sorted(zf.namelist()):
            if not name.endswith(".csv"):
                continue
            header, n, first, last, sample = table(zf, name)
            tables[name] = (header, n, first, last, sample)
            print(f"\n{mask(name)}: {n} rows")
            print("  columns: " + ", ".join(mask(h) for h in (header or [])))
            if first and name not in ("sections.csv", "template.csv", "labels.csv", "events.csv"):
                ts_idx = next((k for k, h in enumerate(header) if h.startswith("timestamp [ns]") or h.startswith("start timestamp [ns]")), None)
                if ts_idx is not None:
                    t0, t1 = int(first[ts_idx]), int(last[ts_idx])
                    ts = [int(r[ts_idx]) for r in sample]
                    dts = [b - a for a, b in zip(ts, ts[1:]) if b > a]
                    rate = 1e9 / statistics.median(dts) if dts else float("nan")
                    print(f"  time stamps: span {(t1 - t0) / 1e9:.3f} s; median spacing of the first rows: {rate:.1f} Hz")
        # the video
        vid = next((n for n in zf.namelist() if n.lower().endswith(".mp4")), None)
        print("\nvideo:")
        if vid is None:
            print("  no mp4 in the zip")
            return
        try:
            m = zipmember.locate_stored(path, vid)
        except zipmember.NotStreamable as e:
            print("  NOT streamable:", mask(e))
            return
        print(f"  stored uncompressed: data start at byte {m.offset} of the zip, {m.size} bytes")
        # compare a few ranges read directly with what the zip library returns (proves the offset is right)
        ok = True
        with zf.open(vid) as zfp:
            for start in (0, 1_000_000, m.size // 2, max(0, m.size - 4096)):
                zfp.seek(start)
                a = zfp.read(4096)
                b = zipmember.read_range(m, start, 4096)
                ok &= a == b
        print(f"  byte ranges read straight from the zip equal what the zip library unpacks: {ok}")
        info = mp4probe.probe(lambda off, n: zipmember.read_range(m, off, n), m.size)
        print(f"  top-level boxes in order: {' '.join(info['top_level'])}   (index before picture data: {info['moov_before_mdat']}; index {info['moov_bytes'] / 1e3:.0f} KB)")
        print(f"  duration: {info['duration_s']:.3f} s")
        for tr in info["tracks"]:
            fps = f", {tr['fps']:.2f} frames/s" if tr.get("fps") else ""
            wh = f", {tr['width']:.0f}x{tr['height']:.0f}" if tr["width"] else ""
            print(f"  track: {tr['handler']} {tr['codec']}{wh}, {tr['frames']} samples{fps}, edit list: {tr['edit_list']}")
        for tr in info["tracks"]:
            if tr.get("edits"):
                ts = info["movie_timescale"]
                shown = ", ".join(f"[shows {e['segment_duration'] / ts:.3f} s of movie time, starting at media time {e['media_time']}"
                                  f"{' = empty edit (a delay)' if e['media_time'] == -1 else ''}]" for e in tr["edits"])
                print(f"  edit list of the {tr['handler']} track: {shown}")
        wt = next((v for k, v in tables.items() if k.endswith("world_timestamps.csv")), None)
        if wt and wt[1]:
            header, n, first, last, sample = wt
            ts_idx = next((k for k, h in enumerate(header) if h.startswith("timestamp [ns]")), None)
            if ts_idx is not None:
                span = (int(last[ts_idx]) - int(first[ts_idx])) / 1e9
                print(f"  world_timestamps.csv: {n} frames spanning {span:.3f} s  (video duration - span = {info['duration_s'] - span:+.3f} s)")
                if info_start is not None:
                    print(f"  info.json start_time minus the first world time stamp: {(info_start - int(first[ts_idx])) / 1e6:+.3f} ms")
                vframes = next((t["frames"] for t in info["tracks"] if t["handler"] == "vide"), None)
                print(f"  video frame count {vframes} vs world_timestamps rows {n}: {'equal' if vframes == n else 'DIFFERENT'}")


def say(line: str = "") -> None:
    print(mask(line))


def _edits_text(rows: list) -> str:
    if not rows:
        return "none"
    parts = []
    for r in rows:
        seg = f"{r['segment_s']:.3f} s" if r["segment_s"] is not None else "an unknown length"
        if r["empty"]:
            parts.append(f"[empty edit of {seg}: a delay]")
        else:
            at = f" from media time {r['media_time']} ticks ({r['media_time_s']:.3f} s)" if r["media_time_s"] is not None else f" from media time {r['media_time']} ticks"
            parts.append(f"[shows {seg}{at}, speed {r['rate']:g}]")
    return " ".join(parts)


def audio_report(path):
    say("sound track of the scene video (structure only: no sound is read, played or kept)")
    with zipfile.ZipFile(path) as zf:
        vids = [n for n in zf.namelist() if n.lower().endswith(".mp4")]
    if not vids:
        say("  no mp4 in the zip")
        return
    try:
        m = zipmember.locate_stored(path, vids[0])
    except zipmember.NotStreamable as e:
        say("  the video cannot be read straight from the zip: " + str(e))
        return
    d = audio_track.describe(m)
    say(f"  movie time scale {d['movie_timescale']}; sound tracks: {d['audio_track_count']}; picture tracks: {d['video']['track_count']}; "
        f"stored in fragments: {'yes' if d['fragmented'] else 'no'}")
    for i, t in enumerate(d["tracks"], 1):
        say(f"  sound track {i}: codec {t['codec']}; AAC object type {t['object_type']} ({t['object_type_name'] or 'unknown'}); "
            f"{t['sample_rate']} Hz; channel configuration {t['channels']}; HE-AAC signalled: {'yes' if t['he_aac'] else 'no'}")
        if t["sample_count"]:
            if t["regular_timing"] is None:
                timing = "unknown"
            elif t["regular_timing"]:
                timing = f"regular ({t['delta_min']} ticks each)"
            else:
                timing = f"irregular ({t['delta_min']} to {t['delta_max']} ticks)"
            mean = f", mean {t['mean_frame_samples']:.1f} samples" if t["mean_frame_samples"] else ""
            say(f"    frames: {t['sample_count']}; time stamps: {timing}{mean}")
        say(f"    media time scale {t['media_timescale']} ticks per second; first decode time {t['first_dts']} (a classic mp4 starts its time table at 0 by definition: "
            f"a delay is in the edit list); length {t['media_duration_s']:.3f} s" if t["media_duration_s"] is not None else "    no media length")
        if t["au_bytes"]:
            say(f"    frame size: smallest {t['au_bytes']['min']}, median {t['au_bytes']['median']}, largest {t['au_bytes']['max']} bytes; "
                f"mean bit rate {t['mean_kbps']:.1f} kbit/s")
        if t["chunks"] is not None:
            say(f"    chunks: {t['chunks']} ({'64' if t['co64'] else '32'}-bit offsets)")
        say("    edit list: " + _edits_text(t["edits"]))
        if t["problems"]:
            say("    not readable because: " + ", ".join(t["problems"]))
    if len(d["tracks"]) < d["audio_track_count"]:
        say(f"  ({d['audio_track_count'] - len(d['tracks'])} more sound tracks not shown)")
    say("  picture track edit list: " + _edits_text(d["video"]["edits"])
        + (f"; the first picture appears {d['video']['lead_in_s']:.3f} s after movie time 0" if d["video"]["lead_in_s"] else ""))
    picture_s = None
    try:
        info = mp4probe.probe(lambda off, n: zipmember.read_range(m, off, n), m.size)
        v = next((t for t in info["tracks"] if t["handler"] == "vide" and t["timescale"] and t["duration"]), None)
        picture_s = v["duration"] / v["timescale"] if v else None
    except (mp4probe.Mp4Error, struct.error, ValueError, IndexError, OverflowError):
        pass
    if picture_s is not None:
        say(f"  picture track length: {picture_s:.3f} s")
    if d["first_frame_ms"] is not None:
        say(f"  the first sound frame starts at {d['first_frame_ms']:.3f} ms on the picture's clock (negative: before the first picture)")
        if picture_s is not None:
            gap = d["end_ms"] - picture_s * 1000
            say(f"  the sound ends at {d['end_ms'] / 1000:.3f} s, the picture at {picture_s:.3f} s on that clock: the sound ends {abs(gap):.1f} ms "
                f"{'after' if gap > 0 else 'before'} the picture")
    v = d["verdict"]
    say("  GazeWake can read this sound track and place it on the picture's clock by the numbers above. How the recording app stamped sound against picture is "
        "not known from this: the audio-to-video offset of this recording is not measured." if v["readable"]
        else f"  GazeWake cannot read this sound track ({v['code']}): {v['message']}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--audio"]
    if len(args) != 1 or len(sys.argv) - 1 - len(args) > 1:
        sys.exit(__doc__)
    main(args[0], audio="--audio" in sys.argv[1:])
