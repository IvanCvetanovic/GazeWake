"""A made-up 'engine' for the tests of gazewake/face_engine.py. It is a stand-alone script that the tests copy into a temporary engine folder and start as a child process through the real
runner. It reads nothing but its arguments, makes up the same numbers every time (formulas below) and prints the lines of the agreed format. There is no engine, no model and no picture here.

    python fake_face_engine.py MODE [--report FILE] [--gate NAME] [--hold NAME] [--grandchild] [--steps N] [--frames N] [--msg-len N] [--blank] [--chatter] [--exit-code N]
                               [--progress-spam] [--no-newline] [--echo-parent N] [--echo-env NAME] [--msg-pad N] VIDEO

MODES (15): ok, crash, garbage, flood, leak, badrange, hang, noexit, grandchild, slow, empty, decreasing, strings, huge, error.
OPTIONS
  --gate NAME     before anything else, wait until a file NAME exists in the working folder (the test makes it when it is ready)
  --grandchild    start a grandchild process that outlives this one (the mode 'grandchild' does it too)
  --report FILE   after the grandchild exists, write FILE (in the working folder, atomically): process id, grandchild id, the names of the environment variables, argv, cwd and whether stdin
                  is empty
  --hold NAME     after the report, wait until a file NAME exists in the working folder
  --steps N       (slow) print the rows in N batches; batch i is printed when a file step_i exists
  --frames N      number of frames (default 20)
  --msg-len N     (error) the length of the words of the error line (default 160)
  --echo-parent N (error) the words name the N-th folder above the video file instead of the file (1 = the folder called face_camera, 2 = the folder of the recording ...)
  --echo-env NAME (error) the words hold the value of the environment variable NAME of this process (if it has one) as well
  --msg-pad N     (error) N dots come before the name that the words hold (so that a name can begin just before the end of the cap of 200 characters)
  --blank         (flood) print empty lines only
  --chatter       (hang) wait for a file chat, then print some lines that are not valid and go on printing empty lines, instead of staying silent
  --exit-code N   (ok and the like) leave with this exit code after the done line
  --progress-spam (ok and the like) print 17 progress lines (0, 1/16 ... 1) before the first row
  --no-newline    (ok and the like) print the done line without the new line at its end
Every wait ends by itself after SELF_END_S seconds on a monotonic clock, so that a test that fails never leaves a process behind for ever.

THE NUMBERS. Frame k (0 to N-1) is at k * 100 ms. found is 0 for the frames 7 and 9; the confidence is 0.2 for the frame 8 and 0.9 for the others. The columns are
AU01_r = k % 5, AU06_r = 2.5, AU12_r = k / 10 (one decimal), AU12_c = k % 2. With the 200 ms steps a step j holds the frames 2j and 2j+1.
"""
import json
import os
import stat
import subprocess
import sys
import time

SELF_END_S = 120
HEADER = ["AU01_r", "AU06_r", "AU12_r", "AU12_c"]
MODES = ("ok", "crash", "garbage", "flood", "leak", "badrange", "hang", "noexit", "grandchild", "slow", "empty", "decreasing", "strings", "huge", "error")
CANARY_NUMBER = "7777.5"
CANARY_KEY = "face_box"


def now():
    return time.monotonic()


def wait_for(name):
    end = now() + SELF_END_S
    while not os.path.exists(name):
        if now() > end:
            os._exit(9)
        time.sleep(0.005)


def put(text):
    """One line, flushed at once."""
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def line(obj):
    put(json.dumps(obj, separators=(",", ":")))


def hello():
    line({"type": "hello", "protocol": 1, "engine": "fake engine", "version": "0.1"})


def header(names=None):
    line({"type": "header", "columns": list(HEADER if names is None else names)})


def cells(k, t_ms=None):
    found = 0 if k in (7, 9) else 1
    conf = 0.2 if k == 8 else 0.9
    return [k * 100 if t_ms is None else t_ms, found, conf, float(k % 5), 2.5, round(k / 10, 1), k % 2]


def row(k, t_ms=None):
    line({"type": "row", "r": cells(k, t_ms)})


def done(n, newline=True):
    text = json.dumps({"type": "done", "frames": n}, separators=(",", ":")).encode("ascii")
    sys.stdout.buffer.write(text + (bytes([10]) if newline else b""))
    sys.stdout.buffer.flush()


def spend_time():
    """Stay for ever (until SELF_END_S)."""
    end = now() + SELF_END_S
    while now() < end:
        time.sleep(0.02)
    os._exit(9)


def start_grandchild():
    code = "import time\nend = time.monotonic() + %d\nwhile time.monotonic() < end:\n    time.sleep(0.02)\n" % SELF_END_S
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    child = subprocess.Popen([sys.executable, "-I", "-B", "-c", code], stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=subprocess.DEVNULL, creationflags=flags)   # holds the output pipe
    return child.pid


def write_report(path, grandchild, argv):
    mode = os.fstat(0).st_mode
    stdin_kind = "char" if stat.S_ISCHR(mode) else "pipe" if stat.S_ISFIFO(mode) else "file"
    try:
        stdin_empty = stdin_kind == "char" and os.read(0, 1) == b""         # the empty device: nothing to read
    except OSError:
        stdin_empty = stdin_kind == "char"
    report = {"pid": os.getpid(), "ppid": os.getppid(), "grandchild": grandchild, "env": sorted(os.environ), "env_values": dict(os.environ), "argv": argv, "cwd": os.getcwd(), "stdin_empty": stdin_empty,
              "stdin_kind": stdin_kind, "executable": sys.executable}
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(report, f)
    os.replace(tmp, path)


def parse(argv):
    opts = {"report": None, "gate": None, "hold": None, "grandchild": False, "steps": 0, "frames": 20, "msg_len": 160, "blank": False, "chatter": False, "exit_code": None, "progress_spam": False, "no_newline": False,
            "echo_parent": 0, "echo_env": None, "msg_pad": 0}
    args = list(argv[1:])
    mode = args.pop(0)
    while args:
        a = args.pop(0)
        if a in ("--report", "--gate", "--hold"):
            opts[a[2:]] = args.pop(0)
        elif a == "--echo-env":
            opts["echo_env"] = args.pop(0)
        elif a in ("--steps", "--frames", "--msg-len", "--exit-code", "--echo-parent", "--msg-pad"):
            opts[a[2:].replace("-", "_")] = int(args.pop(0))
        elif a in ("--grandchild", "--blank", "--chatter", "--progress-spam", "--no-newline"):
            opts[a[2:].replace("-", "_")] = True
        else:
            opts["video"] = a
    return mode, opts


def main(argv):
    mode, opts = parse(argv)
    if mode not in MODES:
        os._exit(2)
    n = opts["frames"]
    if opts["gate"]:
        wait_for(opts["gate"])
    grandchild = start_grandchild() if (opts["grandchild"] or mode == "grandchild") else None
    if opts["report"]:
        write_report(opts["report"], grandchild, argv)
    if opts["hold"]:
        wait_for(opts["hold"])
    video = opts.get("video", "")

    if mode == "empty":
        return
    if mode == "huge":
        hello()
        header()
        put(b"x" * 20000)                                    # a line far beyond the limit
        spend_time()
    if mode == "garbage":
        for i in range(300):
            put(b"\xff\xfe not a line %d {{{" % i)
        return
    if mode == "error":
        hello()
        header()
        for k in range(3):
            row(k)
        named = video
        for _ in range(opts["echo_parent"]):
            named = os.path.dirname(named)
        if opts["echo_env"]:
            named = named + " " + os.environ.get(opts["echo_env"], "")
        text = (chr(7) + "." * opts["msg_pad"] + named + " could not be read ").ljust(opts["msg_len"], ".")[:opts["msg_len"]]
        line({"type": "error", "message": text})
        os._exit(1)
    if mode == "flood":
        hello()
        header()
        t = 0
        end = now() + SELF_END_S
        while now() < end:
            if opts["blank"]:
                sys.stdout.buffer.write(bytes([10]) * 4096)
                sys.stdout.buffer.flush()
                continue
            put(json.dumps({"type": "row", "r": [t, 1, 0.9, 1.0, 2.5, 1.0, 1]}))
            t += 1
        os._exit(9)

    hello()
    header(["AU01_r", "name=Alice; DROP TABLE", "AU06_r", "AU12_r", "AU12_c"] if mode == "strings" else None)
    if mode == "crash":
        for k in range(6):
            row(k)
        os._exit(3)
    if mode == "hang":
        for k in range(4):
            row(k)
        if opts["chatter"]:
            wait_for("chat")
            end = now() + SELF_END_S
            count = 0
            while now() < end:
                put(b"")
                if count < 50:
                    put(b"not a line")
                count += 1
                time.sleep(0.01)
            os._exit(9)
        spend_time()
    if mode == "slow":
        steps = opts["steps"]
        if steps:
            per = max(1, -(-n // steps))
            for i in range(steps):
                if i:
                    wait_for("step_%d" % i)
                for k in range(i * per, min(n, (i + 1) * per)):
                    row(k)
                line({"type": "progress", "done": min(1.0, (i + 1) * per / n)})
        else:
            for k in range(n):
                row(k)
                time.sleep(0.01)
        done(n)
        return
    if opts["progress_spam"]:
        for i in range(17):
            line({"type": "progress", "done": i / 16})
    for k in range(n):
        if mode == "strings":
            c = cells(k)
            c = c[:4] + [float(CANARY_NUMBER)] + c[4:]        # the cell of the column that no pattern knows
            if k == 4:
                c[0] = "400"                                  # the time as a text
            elif k == 6:
                c[2] = "0.9"                                  # the confidence as a text
            elif k == 8:
                c[3] = "2.5"                                  # a value as a text
            elif k == 11:
                c[4] = "canary text"                          # a text in the cell of the column that no pattern knows
            line({"type": "row", "r": c})
            continue
        if mode == "decreasing" and k in (5, 12):
            row(k, t_ms=(k - 2) * 100)                        # the time goes back: the line is left out
            continue
        if mode == "badrange":
            c = cells(k)
            if k == 2:
                c[3] = 99.0                                   # beyond the scale
            elif k == 3:
                c[4] = -50.0
            elif k == 4:
                put(('{"type":"row","r":[400,1,0.9,4.0,2.5,1e400,0]}').encode("ascii"))     # not a finite number
                continue
            elif k == 5:
                c[2] = 7.0                                    # a confidence beyond 1: the frame counts as not found
            line({"type": "row", "r": c})
            continue
        row(k)
        if mode == "leak" and k == 3:
            line({"type": "row", "r": cells(3), CANARY_KEY: [10, 20, 30, 40]})
            line({"type": "landmarks", "points": [[float(CANARY_NUMBER), 1.0]]})
            line({"type": "row", "r": cells(3), "embedding": [float(CANARY_NUMBER)] * 8})
        if k % 5 == 4:
            line({"type": "progress", "done": round((k + 1) / n, 2)})
    done(n, newline=not opts["no_newline"])
    if opts["exit_code"]:
        os._exit(opts["exit_code"])
    if mode == "noexit":
        spend_time()


if __name__ == "__main__":
    main(sys.argv)
