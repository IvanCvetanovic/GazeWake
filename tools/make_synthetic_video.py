"""Make a SYNTHETIC test video (an animated canvas with a frame counter, nothing real) with headless Edge's MediaRecorder.

    python -I -B -X utf8 tools/make_synthetic_video.py --out "<folder>/clip.mp4" [--seconds 12] [--size 640x480] [--fps 30]
        [--tone] [--burst-at 2.0,3.7 [--burst-seed 1] [--burst-decay-ms 30]] [--audio-edit empty_ms=500,media_time=2048] [--interleave-s 1.0] [--style street]

The page draws moving shapes and the running frame number, records the canvas for `--seconds` (real time) and posts the bytes back to this
script, which writes them to --out (the container is chosen by what Edge supports: mp4/H.264 if possible, else webm; the file extension is
corrected to match). Prints what was produced and, for mp4, its structure. The output is a test fixture: keep it OUT of the repository
(.gitignore and the commit hook refuse video files).

--style street        (default: pattern, the picture described above) draws a calm, stylised street instead, for pictures that people look at (tools/make_screenshots.py):
                      flat colours, a sky with drifting clouds, four buildings (the second has a shop window under a striped awning), a pavement, a road, three
                      people (dots) walking and a car; no frame counter. Nothing else changes: the recording, the container and the sidecar are made the same way.

Options for trying code that reads the SOUND TRACK (all off by default; without them the output is what it always was, and so is the sidecar):
  --tone                a quiet tone and ONE loud clap-like burst (decaying noise, not seeded) 2 s after the page built its sound graph;
  --burst-at S[,S...]   (implies --tone) instead of that one burst: seeded bursts of decaying white noise, 150 ms long, S seconds after the recorder was
                        started (read on the page's audio clock right after start()). --burst-seed N (default 1) seeds the noise, --burst-decay-ms its decay
                        constant (default 30). Their NOMINAL times are written to the sidecar <name>.frames.json under "clap": {"nominal_times_ms": [...], ...}
                        (not "true" times: the container's own time stamps put a clap 1 to 13 ms away on a clip of 20 s, about 90 ms on one of 130 s; a consumer
                        that needs the container's time works it out from the file's time stamps, as tools/selftest_clap.py does with a reader of its own).
                        "Nominal" means: the time the page scheduled, on its audio clock, counted from the moment start() returned. When this option was written,
                        two clips were decoded in headless Edge (decodeAudioData of the ADTS frames made by gazewake/audio_track.py) and the bursts began within
                        1 ms of that time counted from the first sound frame: an observation of that day, not a promise. How the sound lies against the
                        PICTURE is not known: the recorder stamps both tracks from 0 (the sidecar's "audio": {"minus_video_start_ms": ...} is the difference
                        of the first stamps in its fragmented output, 0.0 in both clips, so it says nothing about audio-to-video sync), hence a clip made here
                        can say where the burst is in the sound track, not what the recorder did with the start of the picture;
  --audio-edit K=V,..   an edit list on the sound track of the classic file: empty_ms (a delay, written in the movie time scale) and media_time (the sound
                        starts at that media time, in ticks of the sound track). The sidecar's "audio" says how much later the sound now plays (edit_shift_ms);
  --interleave-s T      chunks of about T seconds, the chunks of picture and sound alternating in the file (several stco entries and stsc runs).
"""
import argparse
import json
import math
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gazewake import mp4probe  # noqa: E402
import fmp4  # noqa: E402

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

PAGE = """<!doctype html><meta charset=utf-8><title>synthetic video</title><canvas id=c width=%(w)d height=%(h)d></canvas><pre id=log></pre>
<script>
const W=%(w)d, H=%(h)d, FPS=%(fps)d, SECONDS=%(seconds)d, TONE=%(tone)d, BURSTS=%(bursts)s, SEED=%(seed)d, DECAY_MS=%(decay)s, base=location.pathname.replace(/[^/]*$/, "");
function mulberry32(a){ return function(){ a|=0; a=a+0x6D2B79F5|0; let t=Math.imul(a^a>>>15,1|a); t=t+Math.imul(t^t>>>7,61|t)^t; return ((t^t>>>14)>>>0)/4294967296; }; }
const cv=document.getElementById("c"), g=cv.getContext("2d"), log=document.getElementById("log");
let frame=0;
function draw(){
  const t=frame/FPS;
  g.fillStyle="hsl("+((frame*2)%%360)+",35%%35%%)"; g.fillStyle="#2a3b4c"; g.fillRect(0,0,W,H);
  g.fillStyle="#ddd"; g.fillRect(0,H*0.62,W,H*0.38);
  g.fillStyle="#e8a33d"; g.beginPath(); g.arc(W*(0.15+0.7*((t/6)%%1)), H*0.4+40*Math.sin(t*3), 38, 0, 7); g.fill();
  g.fillStyle="#58a"; g.fillRect(W*0.5+120*Math.cos(t), H*0.7, 60, 60);
  g.fillStyle="#fff"; g.font="bold 48px Consolas, monospace"; g.fillText("frame "+frame, 24, 64);
  g.font="24px Consolas, monospace"; g.fillText("t = "+t.toFixed(3)+" s", 24, 104);
  frame++;
}
async function main(){
  const types=TONE?["video/mp4;codecs=avc1.42E01E,mp4a.40.2"]:["video/mp4;codecs=avc1.42E01E","video/mp4;codecs=avc1","video/mp4","video/webm;codecs=h264","video/webm;codecs=vp9","video/webm;codecs=vp8","video/webm"];
  const supported=types.filter(t=>window.MediaRecorder&&MediaRecorder.isTypeSupported(t));
  log.textContent="supported: "+supported.join(", ");
  if(!supported.length){ await fetch(base+"fail",{method:"POST",body:"no supported recording type"}); return; }
  const mime=supported[0];
  const stream=cv.captureStream(FPS);
  let ac=null, dest=null; const prepared=[];
  if(TONE){                                              // a quiet steady tone, and a loud "clap" (a short burst of noise) 2 s after the start
    ac=new AudioContext(); await ac.resume();
    dest=ac.createMediaStreamDestination();
    const tone=ac.createOscillator(), toneGain=ac.createGain();
    tone.frequency.value=220; toneGain.gain.value=0.05; tone.connect(toneGain); toneGain.connect(dest); tone.start();
    const noise=ac.createBuffer(1, Math.floor(ac.sampleRate*0.15), ac.sampleRate), d=noise.getChannelData(0);
    for(let i=0;i<d.length;i++) d[i]=(Math.random()*2-1)*Math.exp(-i/(ac.sampleRate*0.03));
    const clap=ac.createBufferSource(), clapGain=ac.createGain();
    clap.buffer=noise; clapGain.gain.value=0.9; clap.connect(clapGain); clapGain.connect(dest); if(!BURSTS.length) clap.start(ac.currentTime+2);
    dest.stream.getAudioTracks().forEach(t=>stream.addTrack(t));
    BURSTS.forEach((at,k)=>{                             // seeded bursts (--burst-at): the buffers are made now, started right after the recorder was
      const rnd=mulberry32(SEED+k), buf=ac.createBuffer(1, Math.floor(ac.sampleRate*0.15), ac.sampleRate), data=buf.getChannelData(0);
      for(let i=0;i<data.length;i++) data[i]=(rnd()*2-1)*Math.exp(-i/(ac.sampleRate*DECAY_MS/1000));
      prepared.push([at,buf]);
    });
  }
  const rec=new MediaRecorder(stream,{mimeType:mime,videoBitsPerSecond:2500000});
  const chunks=[]; rec.ondataavailable=e=>{ if(e.data.size) chunks.push(e.data); };
  const done=new Promise(r=>rec.onstop=r);
  draw(); rec.start(1000);
  if(ac&&prepared.length){ const t0=ac.currentTime; prepared.forEach(([at,buf])=>{ const src=ac.createBufferSource(), g=ac.createGain(); src.buffer=buf; g.gain.value=0.9; src.connect(g); g.connect(dest); src.start(t0+at); }); }
  const timer=setInterval(draw,1000/FPS);
  await new Promise(r=>setTimeout(r,SECONDS*1000));
  clearInterval(timer); rec.stop(); await done;
  const blob=new Blob(chunks,{type:mime});
  await fetch(base+"out",{method:"POST",headers:{"X-Mime":mime,"X-Supported":supported.join(","),"X-Frames":String(frame),"X-AudioRate":String(ac?ac.sampleRate:0)},body:blob});
}
main().catch(e=>fetch(base+"fail",{method:"POST",body:String(e)}));
</script>"""


# Replaces the page's draw() when --style street is given (the default page above is not touched). Flat fills only: they compress to a small file with little noise.
STREET_DRAW = """function draw(){
  const t=frame/FPS, R=(c,x,y,w,h)=>{ g.fillStyle=c; g.fillRect(x,y,w,h); }, C=(c,x,y,r)=>{ g.fillStyle=c; g.beginPath(); g.arc(x,y,r,0,7); g.fill(); };
  const gy=H*0.62, road=H*0.71;
  R("#cfe3f1",0,0,W,gy);
  for(let i=0;i<3;i++){ const cx=((W*(0.1+0.38*i)+t*(5+2*i))%(W+200))-100, cy=H*(0.07+0.05*i); C("#f5f9fc",cx,cy,18); C("#f5f9fc",cx+20,cy+4,14); C("#f5f9fc",cx-20,cy+4,13); }
  const B=[[0,0.2,0.2,"#cdbb9f"],[0.2,0.46,0.3,"#b0604a"],[0.46,0.7,0.1,"#8ea2b6"],[0.7,1,0.24,"#d6c37d"]];
  B.forEach(([a,b,top,col],n)=>{ R(col,W*a,H*top,W*(b-a),gy-H*top); R("#00000022",W*a,H*top,W*(b-a),5);
    for(let r=0,y=H*top+14;y<gy-H*0.24;y+=40,r++) for(let k=0,x=W*a+14;x<W*b-30;x+=36,k++) R((r*3+k*2+n)%5==0?"#f2e4a9":"#9db9ce",x,y,20,26); });
  R("#7b4030",W*0.2,gy-H*0.2,W*0.26,H*0.2); R("#f6e8ad",W*0.225,gy-H*0.17,W*0.21,H*0.145);
  [["#d9534f",0.24],["#5b8fc7",0.29],["#8cbf6a",0.34],["#e0a030",0.39]].forEach(([c,x])=>{ R(c,W*x,gy-H*0.1,W*0.035,H*0.075); R("#b99b5a",W*(x-0.01),gy-H*0.025,W*0.055,H*0.01); });
  for(let x=W*0.2,k=0;x<W*0.46;x+=14,k++) R(k%2?"#f5f0e6":"#c44a40",x,gy-H*0.215,Math.min(14,W*0.46-x),H*0.05);
  R("#6b4a3a",W*0.76,gy-H*0.17,W*0.07,H*0.17); R("#e3c25a",W*0.815,gy-H*0.09,5,5);
  R("#b9b3aa",0,gy,W,road-gy); R("#9e9890",0,gy,W,3); R("#5a5f67",0,road,W,H-road);
  for(let x=-((t*60)%90);x<W;x+=90) R("#e9e9e9",x,H*0.87,50,5);
  [[0.49,"#6b9b5e"],[0.9,"#78a867"]].forEach(([x,c])=>{ R("#6e5442",W*x-4,gy-H*0.08,8,H*0.1); C(c,W*x,gy-H*0.12,26); C(c,W*x-14,gy-H*0.09,18); C(c,W*x+14,gy-H*0.09,18); });
  [[30,"#d98a3d",0.66,1],[-24,"#4a7fb5",0.69,1],[16,"#a05a9e",0.675,-1]].forEach(([v,c,fy,d],i)=>{
    const x=((d>0?(W*(0.1+0.3*i)+t*v):(W*(0.8-0.2*i)-t*v))%(W+60)+W+60)%(W+60)-30, y=H*fy+2*Math.sin(t*5+i*2);
    R(c,x-6,y-24,12,26); C("#e8c9a8",x,y-30,6); R("#37404a",x-5,y+2,4,9); R("#37404a",x+1,y+2,4,9); });
  const cx=((t*75)%(W+240))-120, cy=H*0.775; R("#3a6f9f",cx,cy,110,34); R("#3a6f9f",cx+22,cy-22,62,24); R("#cfe3f1",cx+28,cy-18,24,17); R("#cfe3f1",cx+56,cy-18,22,17); C("#262a30",cx+24,cy+34,11); C("#262a30",cx+86,cy+34,11);
  frame++;
}
"""


def seeded_noise(seed: int, count: int) -> list[float]:
    """The first `count` numbers (each in [0, 1)) that the page's mulberry32(seed) gives: the noise of --burst-at is 2 * x - 1 for these, times a decay."""
    a = seed & 0xFFFFFFFF
    out = []
    for _ in range(count):
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = ((a ^ (a >> 15)) * (1 | a)) & 0xFFFFFFFF
        t = (((t + (((t ^ (t >> 7)) * (61 | t)) & 0xFFFFFFFF)) & 0xFFFFFFFF) ^ t)
        out.append(((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296)
    return out


def parse_bursts(text: str | None, seconds: float) -> list[float]:
    """'2.0,3.7' -> [2.0, 3.7]: seconds after the recorder started. ValueError (a sentence) for anything that cannot be a burst of 150 ms inside the clip."""
    if not text:
        return []
    try:
        times = [float(x) for x in text.split(",")]
    except ValueError:
        raise ValueError("--burst-at wants seconds separated by commas, for example 2.0,3.7") from None
    for i, t in enumerate(times):
        if not math.isfinite(t) or t < 0.5 or t > seconds - 0.5:
            raise ValueError(f"a burst at {t} s does not fit a clip of {seconds} s (it must start at least 0.5 s after the start and end 0.35 s before the end)")
        if i and t < times[i - 1] + 0.4:
            raise ValueError("bursts must be in time order and at least 0.4 s apart")
    return times


def parse_edit(text: str | None) -> dict | None:
    """'empty_ms=500,media_time=2048' -> {'empty_ms': 500.0, 'media_time': 2048}; None for nothing."""
    if not text:
        return None
    out: dict = {}
    for part in text.split(","):
        key, _, value = part.partition("=")
        if key not in ("empty_ms", "media_time") or not value:
            raise ValueError("--audio-edit wants empty_ms=<milliseconds> and/or media_time=<ticks>, for example empty_ms=500,media_time=2048")
        try:
            out[key] = float(value) if key == "empty_ms" else int(value)
        except ValueError:
            raise ValueError(f"--audio-edit: {value!r} is not a number") from None
        if out[key] < 0:
            raise ValueError("--audio-edit: the numbers cannot be negative")
    return out


def sidecar_dict(fps: int, pts_ms: list, *, bursts: list, seed: int, decay_ms: float, audio_rate: int, edit: dict | None, interleave_s: float | None, facts: dict) -> dict:
    """What goes into <name>.frames.json: always fps and pts_ms (as before); "clap" and "audio" only when one of the sound options was used."""
    side: dict = {"fps": fps, "pts_ms": pts_ms}
    if bursts:
        side["clap"] = {"nominal_times_ms": [round(t * 1000.0, 3) for t in bursts], "basis": "nominal: seconds after the recorder's start() returned, on the page's audio clock, as the sound track counts "
                        "them from its first frame; against the picture it is not known (the recorder stamps both tracks from 0): measure it in the file", "seed": seed, "decay_ms": decay_ms, "length_ms": 150, "gain": 0.9, "audio_rate": audio_rate,
                        "noise": "white, 2 * mulberry32(seed + k)() - 1 times exp(-i / (rate * decay)) for burst k"}
    if bursts or edit or interleave_s:
        side["audio"] = {"timescale": facts.get("audio_timescale"), "minus_video_start_ms": facts.get("audio_minus_video_start_ms"), "edit": edit,
                         "edit_shift_ms": facts.get("audio_edit_shift_ms", 0.0), "interleave_s": interleave_s}
    return side


class Collector(ThreadingHTTPServer):
    token = secrets.token_urlsafe(12)
    result: dict = {}
    page = ""
    done = threading.Event()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == f"/t/{self.server.token}/":
            b = self.server.page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n)
        if self.path == f"/t/{self.server.token}/out":
            self.server.result = {"bytes": body, "mime": self.headers.get("X-Mime", ""), "supported": self.headers.get("X-Supported", ""), "frames": int(self.headers.get("X-Frames", "0")), "audio_rate": int(self.headers.get("X-AudioRate", "0"))}
        elif self.path == f"/t/{self.server.token}/fail":
            self.server.result = {"error": body.decode("utf-8", "replace")}
        self.send_response(204)
        self.end_headers()
        self.server.done.set()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seconds", type=int, default=12)
    ap.add_argument("--size", default="640x480")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--tone", action="store_true", help="also record a sound track (AAC): a quiet tone and a loud clap-like burst 2 s after the start; mp4 only")
    ap.add_argument("--burst-at", default=None, help="seconds after the recorder's start, comma separated: seeded noise bursts instead of the one burst of --tone (implies --tone)")
    ap.add_argument("--burst-seed", type=int, default=1, help="seed of the noise of --burst-at (default 1)")
    ap.add_argument("--burst-decay-ms", type=float, default=30.0, help="decay constant of the bursts of --burst-at in ms (default 30)")
    ap.add_argument("--audio-edit", default=None, help="an edit list on the sound track, for example empty_ms=500,media_time=2048")
    ap.add_argument("--interleave-s", type=float, default=None, help="chunks of about this many seconds, picture and sound alternating (default: one chunk per track)")
    ap.add_argument("--style", choices=("pattern", "street"), default="pattern", help="the picture: pattern (default: a test pattern with a frame counter) or street (a calm, stylised street)")
    ap.add_argument("--edge", default=next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None))
    a = ap.parse_args()
    try:
        bursts, edit = parse_bursts(a.burst_at, a.seconds), parse_edit(a.audio_edit)
    except ValueError as e:
        ap.error(str(e))
    if not math.isfinite(a.burst_decay_ms) or not 1.0 <= a.burst_decay_ms <= 500.0:
        ap.error("--burst-decay-ms must be between 1 and 500")
    if a.interleave_s is not None and not (math.isfinite(a.interleave_s) and a.interleave_s > 0):
        ap.error("--interleave-s must be a positive number of seconds")
    if bursts:
        a.tone = True
    if edit and not a.tone:
        ap.error("--audio-edit needs a sound track: add --tone (or --burst-at)")
    w, h = (int(x) for x in a.size.lower().split("x"))
    srv = Collector(("127.0.0.1", 0), H)
    srv.page = PAGE % {"w": w, "h": h, "fps": a.fps, "seconds": a.seconds, "tone": 1 if a.tone else 0, "bursts": json.dumps(bursts), "seed": a.burst_seed, "decay": repr(a.burst_decay_ms)}
    if a.style == "street":
        srv.page = srv.page.replace("function draw(){", STREET_DRAW + "function draw_pattern(){", 1)       # the later draw() of the page is the street (only here; the default page is unchanged)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix="gazewake_gen_")
    url = f"http://127.0.0.1:{srv.server_address[1]}/t/{srv.token}/"
    proc = subprocess.Popen([a.edge, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--disable-sync", "--mute-audio",
                             "--autoplay-policy=no-user-gesture-required", f"--user-data-dir={profile}", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ok = srv.done.wait(a.seconds + 60)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(profile, ignore_errors=True)
    r = srv.result
    if not ok or "error" in r:
        print("FAILED:", r.get("error", "timeout"))
        return 1
    ext = ".mp4" if r["mime"].startswith("video/mp4") else ".webm"
    out = Path(a.out).with_suffix(ext)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = r["bytes"]
    if ext == ".mp4":                                                  # fragmented mp4 -> classic mp4 with the index first, like the real eye-tracker videos
        facts: dict = {}
        classic, pts_ms = fmp4.remux(data, interleave_s=a.interleave_s, audio_edit=edit, facts=facts)
        print(f"remuxed the fragmented mp4 ({len(data)} bytes) into a classic one ({len(classic)} bytes), {len(pts_ms)} frames")
        data = classic
        side = sidecar_dict(a.fps, pts_ms, bursts=bursts, seed=a.burst_seed, decay_ms=a.burst_decay_ms, audio_rate=r.get("audio_rate", 0), edit=edit, interleave_s=a.interleave_s, facts=facts)
        out.with_suffix(".frames.json").write_text(json.dumps(side), encoding="utf-8")
        if "clap" in side:
            print(f"seeded bursts at {side['clap']['nominal_times_ms']} ms (nominal, seed {a.burst_seed}); first sound stamp minus first picture stamp in the recorder's output: "
                  f"{facts.get('audio_minus_video_start_ms')} ms")
    out.write_bytes(data)
    print(f"wrote {out.name}: {len(data) / 1e6:.2f} MB, recorded type {r['mime']}, {r['frames']} frames drawn")
    print("types this Edge can record:", r["supported"])
    if ext == ".mp4":
        with open(out, "rb") as f:
            def read(off, n):
                f.seek(off)
                return f.read(n)
            info = mp4probe.probe(read, out.stat().st_size)
        print("mp4 structure:", json.dumps({k: info[k] for k in ("top_level", "moov_before_mdat", "duration_s")}))
        for t in info["tracks"]:
            print("  track:", {k: t.get(k) for k in ("handler", "codec", "width", "height", "frames", "fps", "edit_list", "timescale", "duration")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
