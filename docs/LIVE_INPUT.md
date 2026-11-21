# Live sensor input and recording: a briefing for the person who sets it up

**This file is for the repository only.** It is not in the release zip, and none of the guides that go into the zip point to it. It is written for a researcher or the owner of a PC who wants GazeWake to take in the numbers of a sensor while it runs, to keep them in files, and to look at them next to a recording. Where it says what the program does, the final code is the truth (`docs/FEATURES_SPEC.md` section 17 and `docs/INTERFACES.md` section 16 have the details).

## Read this first

- **The feature is off unless the owner of the PC switches it on** (section 2). With it off there is no tab, no page, no route, no thread, no connection and no file or folder: GazeWake behaves as if the feature did not exist.
- **It was built and tested with made-up data only: simulated streams, loopback sockets (the PC talking to itself), fake clocks and stand-in packages.** No real device was available and none was used. **Nothing in this file says that GazeWake works with any device, sensor, product or package.** Every kind of source except the made-up one is reported as **unverified** in every answer, and the tab shows a banner for as long as any source is made-up or unverified.
- **Four of the six kinds of source (`lsl`, `pupil_realtime`, `serial`, `ble`) are thin shims over packages that the owner installs by hand.** GazeWake never installs, bundles or loads them unless a source of that kind is started. The calls in the shims were written from the published code of those packages and never run against the real packages. Whether another version of a package, or a real device, behaves as the stand-ins of the tests do is **not known**.
- **GazeWake only receives.** It has no button, route or call that sends a value to a device. What a library or the operating system does on its own when a port or a connection is opened is outside GazeWake's control (section 5 says what is known).
- **Times from a sensor are not times of the eye-tracker clock.** GazeWake stamps most values with the PC's clock at the moment they arrive. Nobody has compared that clock with the clock of an eye tracker, so the shift between a live session and a recording is typed by hand in the Alignment tab (section 9).
- **GazeWake never writes `live.json`.** Only a person does.

## 1. What it is, and what it is not

A **source** is something that sends numbers: a made-up test wave, a device on the local network that sends lines of numbers, a lab streaming layer, an eye-tracker client library, a cable (serial) or a Bluetooth heart-rate belt. The owner lists the sources in a hand-written file `live.json`. The **Live tab** (the ninth tab of the analysis panel when everything optional is on) shows what each source sends as small charts, drawn by hand on a canvas, and keeps the newest two minutes or so in memory. A **recording** (a live session) writes what the chosen sources send to files on this PC. Afterwards a session can be looked at next to a recording of the viewer: GazeWake makes an ordinary signals file of it that the existing importer reads, and the Alignment tab shifts it by hand.

What it is **not**:
- Not a recorder of video, sound, pictures or anything but numbers. Nothing from a camera or a microphone is read.
- Not part of a recording of the viewer. A live session belongs to no recording; it is kept in a folder of its own (section 7).
- Not a way to start GazeWake without a recording. GazeWake still needs a recording to start (section 10: not built, needs the owner's approval). A live session is recorded **inside a normal run** of GazeWake.
- Not a check of a sensor. It shows and keeps what arrived. It does not say a value is right.
- Not a way to control a device. It receives; it sends nothing.

## 2. Switching it on

Only the owner of the PC does this, and GazeWake never makes the file for you. Either:
- make a plain text file `features.txt` in GazeWake's own folder (Windows key + R, type `%LOCALAPPDATA%\GazeWake`, press Enter) that contains the word `live` (a line that starts with `#` is a note; Notepad can save it as `features.txt.txt`: show the file name extensions in Explorer and look; save it as UTF-8 or Unicode), or
- set the environment variable `GAZEWAKE_FEATURES` to `live` before starting GazeWake.

Several words can be given (`stimulus live`). The switch is read once when GazeWake starts: close GazeWake and start it again. The tab **Live** then appears after the other tabs of the analysis panel (key **M**). With the switch off the program never imports the feature (not even its six modules), the page files `js/live.js` and `css/live.css` answer the ordinary "not found" in any letter case, and the answers of every older route are the same bytes as without the feature (`tests/test_live_dormant.py`).

When the switch is on but `live.json` is missing or has no sources, the tab says so calmly ("Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed"). That is a normal state, not an error.

## 3. live.json

**Where.** In GazeWake's own folder, next to `features.txt`: `%LOCALAPPDATA%\GazeWake\live.json` (or `GAZEWAKE_HOME`). It is **read when the tab first asks**, never when GazeWake starts, and again when the person presses **Read live.json again** in the tab (the button shows when no source is listed or the file has notes; it is refused while a source or a recording is running). A folder on a network is not read. A file larger than 64 KB, a file that is not UTF-8 (a BOM and UTF-16 with a BOM are accepted), the same setting written twice in one block, a number that is not a plain number (`NaN`, `1e400`) and a block nested very deeply make the whole file unusable, with one plain sentence each.

**Who writes it.** Only a person, with a text editor. The browser never sends a host, a port, a path or a device name: it sends only the **ids** of sources that this file lists. The release build refuses to pack a `live.json` that lies in the program folder.

**The top level.** `{"version": 1, "note": "...", "sources": [...]}`: `version` must be 1; `note` is for the person (at most 400 characters); `sources` is a list of 1 to 8 sources (more are cut with a note). A setting of the top level that GazeWake does not know gets a note. An `enabled` setting is not used (the switch is `features.txt`).

**A source** has these settings (a setting that is not listed for its kind is refused, and so is a missing one that is required):

| Setting | Meaning |
|---|---|
| `id` | required. 1 to 24 characters: lower-case letters, digits and underscores, starting with a letter. It becomes part of file names, so it is **at most 16 characters for `tcp_lines`, 11 for `pupil_realtime`, 19 for `serial`, 22 for `lsl` and `ble`, 24 for `simulated`** (the stem of a file name, with a part number, must stay within 40 characters). An id that looks like an identifier of a person or a recording (a long run of the letters a to f and digits) is refused. |
| `kind` | required. One of `simulated`, `tcp_lines`, `lsl`, `pupil_realtime`, `serial`, `ble`. |
| `label` | what the tab shows (1 to 60 characters). It is **only ever taken from this file**, never from the name a device gives its stream. A device may be named here, by the owner, and nowhere else. |
| `rate_hz` | samples per second, above 0 and at most 1,000. Required for `simulated`; for the others it is the rate the device is **said** to send (the tab also shows the measured rate). It sets how a batch of values is spread in time and how many values a silence holds (section 6). |
| `max_gap_s`, `stall_s` | optional, seconds above 0 and at most 86,400 (section 6). |
| `channels` | required. A list of 1 to 60 channels. A channel is `{"label": "...", "unit": "..."}` (a plain text is a label without a unit). A simulated channel also takes `wave`, `frequency_hz`, `amplitude` and `offset`. Channels are **by position**: the first channel is the first number of a line, the first field of an adapter, and so on. |
| the settings of the kind | see section 4 |

Rules that keep the files readable by the importer: at most 60 channels; a label and a unit of 60 and 20 characters; no `[ ] , ; "` and no line break in a label or a unit; a label does not start with `=`, `+`, `-` or `@` (a spreadsheet would read it as a formula); a label (also with its unit) may not be one of the names of a time column (`time`, `time_utc`, `timestamp_ns`, `timestamp [ns]`, `unix_ms`, `unix_s`, `time_local`); a label may not end with a bracket or a parenthesis (the importer would read it as a unit: write the unit in `unit`); two channels of one source may not have the same label. The rate times the number of channels is at most **10,000 values per second for one source and 20,000 for all sources together** (a gaze stream of 10 channels at 200 Hz is 2,000).

**What goes wrong is said in words, and only the source that is wrong is dropped.** A problem in one source gives a sentence that starts "Source 2: ..." and the other sources stay. No sentence repeats a value from the file. Examples of the sentences (the tab shows them under "Notes about live.json"):
- `Source 1: 'kind' must be one of: simulated, tcp_lines, lsl, pupil_realtime, serial, ble.`
- `Source 1: 'rate_hz' is required for a simulated source.`
- `Source 2: these settings are missing: host, port.`
- `Source 1: Channel 1: the label must be 1 to 60 characters and the unit at most 20, without line breaks or any of [ ] , ; " in them.` (for a label such as `Heart rate [bpm]`)
- `Source 1: Channel 1: this label (with its unit) would be taken for the time column of a signals file. Choose another label.` (for `Time`)
- `Source 1: Channel 1: the label ends with a bracket or a parenthesis, which a signals file would read as a unit. Put the unit in the 'unit' setting and take it out of the label.` (for `Heart rate (bpm)`)
- `Source 1: The 'host' setting cannot be used. That address is not on this PC or its local network. GazeWake connects only to such addresses, so a device on the internet cannot be used.`
- `Source 1: no 'rate_hz' is given. Values that arrive together then get times only a billionth of a second apart, which the viewer draws as steps. Write 'rate_hz' as the number of values per second that the device sends.` (a note, not a refusal: the source stays; it is given for a source that is stamped on arrival and has no rate)

### Made-up examples

Everything below is made up. The labels, ids, addresses and numbers are examples to change. A lab address of the form 192.168.x.y is one of the private ranges that the guard accepts (section 5).

**Only made-up data (a way to try the tab).**

```json
{
  "version": 1,
  "note": "Made-up example for trying the Live tab.",
  "sources": [
    {
      "id": "demo_wave",
      "kind": "simulated",
      "label": "Made-up test wave",
      "rate_hz": 50,
      "channels": [
        { "label": "Sine", "unit": "a.u.", "wave": "sine", "frequency_hz": 0.5, "amplitude": 1, "offset": 0 },
        { "label": "Square", "unit": "a.u.", "wave": "square", "frequency_hz": 0.25, "amplitude": 2, "offset": 5 }
      ]
    }
  ]
}
```

**Lines of numbers from a device on the local network** (one line is one reading; the numbers are in channel order; the separator is `comma`, `semicolon`, `tab` or `space`).

```json
{
  "version": 1,
  "sources": [
    {
      "id": "lab_lines",
      "kind": "tcp_lines",
      "label": "Numbers over the local network",
      "host": "192.168.1.50",
      "port": 9000,
      "separator": "comma",
      "rate_hz": 10,
      "stall_s": 5,
      "channels": [
        { "label": "Temperature", "unit": "degC" },
        { "label": "Humidity", "unit": "%" }
      ]
    }
  ]
}
```

**A cable, a lab streaming layer and an eye-tracker client library** (three sources in one file; none of them was ever run against a real device or a real package).

```json
{
  "version": 1,
  "sources": [
    {
      "id": "cable_line",
      "kind": "serial",
      "label": "Cable line",
      "port_name": "COM3",
      "baud": 115200,
      "separator": "semicolon",
      "rate_hz": 1,
      "channels": [ { "label": "Reading", "unit": "a.u." } ]
    },
    {
      "id": "lab_stream",
      "kind": "lsl",
      "label": "Lab stream",
      "stream_name": "example_stream",
      "rate_hz": 100,
      "channels": [ { "label": "Channel one" }, { "label": "Channel two" } ]
    },
    {
      "id": "gaze_link",
      "kind": "pupil_realtime",
      "label": "Eye-tracker client",
      "rate_hz": 200,
      "channels": [
        { "label": "Gaze x", "unit": "px" },
        { "label": "Gaze y", "unit": "px" },
        { "label": "Worn" }
      ]
    }
  ]
}
```

A `ble` source needs an `address` (the Bluetooth address of the device, which the owner writes: six pairs of letters and digits with colons between them, or the long form with dashes; this file does not give an example, because it would look like a real identifier), an optional `profile` (only `heart_rate`), and up to four channels (section 4).

## 4. The kinds of source, and their honest status

| Kind | What it reads | Settings of the kind | Package it calls | Times | Status |
|---|---|---|---|---|---|
| `simulated` | made-up waves (`sine`, `square`, `ramp`, `constant`), computed from a clock | none (each channel has `wave`, `frequency_hz` (above 0, at most half of `rate_hz`), `amplitude`, `offset`) | none | arrival | **synthetic**: made-up data, stands for no device |
| `tcp_lines` | lines of numbers over TCP from an address on this PC or the local network | `host`, `port` (required), `separator` (default `comma`) | none (standard library) | arrival | **unverified** |
| `lsl` | a stream of numbers of the lab streaming layer, found by name or type | `stream_name` or `stream_type` (at least one) | `pylsl` | the device's own time, mapped | **unverified** |
| `pupil_realtime` | the gaze values of an eye-tracker client library: x, y, worn (1 or 0), left and right pupil diameter (at most 5 channels, by position) | `host` and `port` (both or neither; without them the library searches) | `pupil_labs.realtime_api` | the device's own time, mapped | **unverified** |
| `serial` | lines of numbers from a serial port | `port_name` (such as `COM3`), `baud` (300 to 4,000,000; default 115200), `separator` | `pyserial` (module `serial`) | arrival | **unverified** |
| `ble` | the standard heart-rate notifications of a Bluetooth belt: heart rate, RR interval (ms), energy expended, sensor contact (at most 4 channels, by position) | `address` (required), `profile` (`heart_rate`) | `bleak` | arrival | **unverified** |

- **"Package it calls" is not a statement that it works with that package.** It is the one place that says which package the shim imports, inside `open()`, when a source of that kind is started and only if it is listed in `live.json`. The shims were written from the published code of the packages (read in November 2026); no package was installed or run to write them; the tests put stand-in modules of our own into `sys.modules`. A package that is not installed, or whose native part cannot be loaded, gives the fixed sentence "This kind of source is not set up on this PC" and nothing else.
- **Licences.** The packages are installed by the owner and are never bundled or vendored. Some of them need further packages of their own (some of those under other licences). The review of the licences of these packages and of what they pull in is **still open**; it is a gate before the feature is offered to anybody else.
- **The honesty table.** `live.VERIFIED` maps every kind to whether anybody has tried it with a real device: **False for every kind except `simulated`**, and `simulated` is only "synthetic". `live.verification(kind)["status"]` is `"synthetic"` or `"unverified"`: there is no value "checked" in the code. A test (`tests/test_live.py`) fails if any other kind is marked verified. Every answer that holds a source says its status, and the tab shows a badge (*Made-up data* or *Unverified*) on every card, and **a banner that cannot be closed** while any source is listed: *Some sources here are made-up or not yet tested with a real device. Timing and values may be wrong. Do not rely on them for a real study until the owner has checked them.*
- **Channels by position.** `pupil_realtime` and `ble` fill their channels from a fixed list of fields; more channels than fields is refused when `live.json` is read. A field a reading does not have is an empty value. A reading of a heart-rate belt that carries several RR intervals gives one row per interval, with the heart rate repeated; the time of an interval inside one notification is not known, so those rows are spread back from the arrival time and flagged `repaired`. Set `rate_hz` and `stall_s` to what the belt sends, or a quiet belt is called stalled after two seconds.

### The verification log

A person with a real device fills in a row **after** trying it, and says exactly what was checked. **A row in this table changes nothing in the program.** The program says "unverified" for every kind except the made-up one whatever this table says, on purpose. Only a reviewed change of the code (`live.VERIFIED` and `live.verification`) together with the guard test of `tests/test_live.py` can change that, and only the owner decides it. The log starts empty.

| adapter | device | package and version | date | who | what was checked | result |
|---|---|---|---|---|---|---|

## 5. The network, in plain words

**Nothing is uploaded.** The first connections that GazeWake opens go only to devices that the owner listed on the local network. What each kind does:

| Kind | Who opens the sockets | What is guarded by GazeWake |
|---|---|---|
| `simulated` | nobody | nothing is opened |
| `tcp_lines` | GazeWake itself, from this PC, **outward** | the address is checked by the code's own guard before any socket exists, and the connection goes to the **checked address**, never to the name again |
| `lsl` | the streaming library | **not guarded.** The library opens its own sockets and **listens on the local network** (multicast, inbound, LAN-wide) to find streams |
| `pupil_realtime` | the client library | **not guarded** for the library's own search: it may open its own sockets and **listen for devices on the local network** (multicast and mDNS, inbound, LAN-wide). When `live.json` gives a `host`, GazeWake checks it before the package is imported and hands the library the checked address |
| `serial` | nobody (the cable port of this PC) | there is no host |
| `ble` | nobody (the Bluetooth radio of this PC, which listens for the device's advertisements while it connects) | there is no host |

**The guard for `tcp_lines`** (`live.check_private_host`, `live.connect_targets`). An address is allowed only inside these ranges: this PC (`127.0.0.0/8`, `::1`), the private ranges of the local network (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, and `fc00::/7` for IPv6), and link-local (`169.254.0.0/16`, `fe80::/10`). An IPv4 address inside an IPv6 one is judged as the IPv4 address. Anything else (a public address, a name that resolves to one) is refused with a plain sentence and **no socket is opened**. Numbers written in other forms (a whole number such as `2130706433`, an octal or hexadecimal part, fewer than four parts), brackets that are not around an IPv6 address, a user name, a path, a port or a zone written into the host, spaces, non-ASCII characters and an underscore are refused before any look-up. A **name** is looked up once, by the PC's name service (which may ask the network's name server; the guard checks the answers, not the question), and **every** address in the answer must be allowed: one public address refuses the name. GazeWake then connects to the returned addresses in the order they were given (at most four), because a name such as `localhost` may answer `::1` first while a device listens on `127.0.0.1` only. The guard has a table of about 30 inputs in its tests and a resolver that the test injects (no name is really looked up).

**What the guard does not cover.** The libraries behind `lsl` and `pupil_realtime` (and the operating system's code for a cable or a Bluetooth radio) are outside it. The first time a library listens on the network, **Windows may show a firewall prompt**; answering it is the owner's decision. GazeWake is built so that no answer or error sentence contains a path, an address, a port, a port name, a device name or an identifier (the tests check every answer, and the lines that the hub hands to its log hook): every problem is one of a few fixed sentences (for example "The device did not accept the connection. Check that it is switched on and sending."), and the text of an exception that a library raised is never passed on.

**GazeWake sends nothing.** The shims call only the library functions that find, open, read and close. No value, command or marker is written to a device by GazeWake (a test lists the calls that a stand-in saw and fails on any other). What the libraries and the operating system do on their own is outside that: opening a serial port is done by the operating system and can restart some boards (it raises a control line); an eye-tracker client library connects to the device's own web interface and subscribes by itself; switching on Bluetooth notifications writes the standard subscription switch of the characteristic (that is how the Bluetooth package does it) and nothing else.

## 6. Clocks and gaps, in plain words

### The clock
- **Rows without a time of their own** (`simulated`, `tcp_lines`, `serial`, `ble`) get the **PC's clock at the moment the batch arrived**. GazeWake reads the wall clock once per session, together with the high-resolution counter (`perf_counter_ns`) at the same moment, and then adds the counter's progress to that anchor. So a later step of the PC clock (a network time update) does **not** move the times of a session; the recorder stores by how much the PC clock stepped and says so in a note when it is 50 ms or more.
- **Why not simply read the wall clock for every row?** On Python 3.11 under Windows `time_ns()` moves in steps of about 15.6 ms. In a check made for this phase 1,000,000 calls gave about 50 different values on 3.11 and nearly 1,000,000 on 3.14 (the plan of the phase recorded 51; a repeat on the PC where this guide was written gave 27 on 3.11 and 816,555 on 3.14: the numbers vary with the PC and its load, the difference does not). Python 3.11 is the oldest supported version, so the design uses the anchored counter. At 200 Hz the plain wall clock would give about three rows the same time, and the viewer's reader would drop the repeats.
- **Rows with a device clock** (`lsl`, `pupil_realtime`) are mapped onto the PC's anchored time with the **smallest delay seen in the last 256 readings**: the offset is never needed in advance, and a mapped time is never later than the time the reading arrived. It can be earlier than the truth by the time the reading spent on the way, which GazeWake does not measure.
- **Strictly increasing.** Within one source the time of a row is always **at least 1 ns after the row before** (`t = max(candidate, previous + 1)`). A row whose time is not the time it came with is flagged `repaired`: for a source stamped on arrival that is every row of a batch except the last (the earlier ones are spread back from the arrival time, one sampling period apart, when `rate_hz` is given; without `rate_hz` they are moved up by a nanosecond each, and `live.json` gets a note that the viewer will then draw a batch as one step), and any row that had to be moved up to stay after the one before.
- **Values.** A value that is not a finite number (`nan`, `inf`, `1e400`, text, nothing) becomes an **empty cell** and the row gets the flag `nonfinite`. A reading with the wrong number of values is refused and counted as `rejected`; it makes no row. A line longer than 8,192 bytes, and a last line cut off by the end of a connection, are dropped and counted.
- **A counter** that a source gives (`device_seq`) lets GazeWake see a repeat (flag `duplicate`), a reading that arrives after a higher number (flag `late`), a jump upwards (the readings in between are `missing`, exactly) and a restart (the number falls by 256 or more). Duplicate and late rows stay in the raw record and are **left out** of the signals file.

### The gaps
One hole in a stream gives **one gap**, whatever noticed it, decided in **one place** (`live.Stream`). The first rule that fits, in this order:

| Kind | When |
|---|---|
| `disconnect` | the connection was lost since the last row |
| `restart` | the device's counter fell by 256 or more |
| `stall` | the silence before this row is at least `stall_s` (default: two seconds, or ten sampling periods when that is longer) |
| `seq_gap` | the device's counter jumped |
| `time_gap` | the silence before this row is more than **2.5 sampling periods** (or more than `max_gap_s` when it is given: that wins over the periods) |

- The silence is the difference of two row times, so a hole that the rows fill (a burst after a delay) is **no gap**, and **jitter of up to 20 % of the period creates none** (two neighbours at most 1.4 periods apart).
- A gap says: from the time of the row before it to the time of the row after it, how many values did not arrive (exact when a counter says it; otherwise rounded from the silence and the rate; empty when neither is known), and a fixed sentence of its kind.
- A source that is stopped and started again inside one recording leaves a `disconnect` gap for the time it was stopped (the new run cannot see the hole before its first row). The same hole seen twice is kept once.
- **Where gaps go.** Every gap is written to `gaps.csv` of the session. In the signals file a gap is **one row with a time and empty cells at 1 ns after the last row before the gap**. That row is what makes the viewer break the line: the viewer joins neighbours that are at most 2.5 times its median step apart, so a hole of one missing value would otherwise be drawn straight across. `tests/test_live.py` and `tests/test_live_roundtrip.py` run the exported file through `signals.parse_signals` and the viewer's own `web/js/tracks.js` (`lineRuns`, under node) and show both: with the row the line breaks, without it it does not. A gap row never begins or ends a part of a file and never takes the time of a real row; a gap that falls on the cut between two parts stays in `gaps.csv` only.
- In the tab a gap is a **break in the line** and a marker of at least three pixels with dashed edges; the card counts the gaps and the values missing.

## 7. Where a session goes

Everything a recording writes lies below `%LOCALAPPDATA%\GazeWake\live\sessions\<id>\` (or `GAZEWAKE_HOME`), **and nowhere else**. The folders `live` and `sessions` are made when the first recording starts; reading, listing and every refusal make no folder. The session id is the UTC start time, `YYYYMMDD-HHMMSS` (with `-2`, `-3` ... when two start in the same second); it carries no label and nothing personal.

| File | What it holds |
|---|---|
| `session.json` | the summary: written first, rewritten every 5 seconds (the heartbeat) and at the end; plain ASCII; the label, start and end, what each source was (kind, status, channels, rate, time basis), counts, notes. Nothing in it is a path. |
| `gaps.csv` | one line per gap of every source: `stream, kind, t_start_ns, t_end_ns, missing_estimate, note`. Only ever added to. |
| `streams\<stem>.raw.csv` | the **raw record** of one source, one line per row, only ever added to: `seq, arrival_ns, device_seq, device_t_ns, t_ns, flags, c1 ... cN`. It is the source of truth and is never changed after the recording. |
| `signals\<stem>.csv` | the file for the viewer, made at the end and again by Rebuild: the header `timestamp [ns],<label> [<unit>],...`, one row per exportable sample, one empty row at each gap. A long session is cut into `<stem>_p001.csv`, `<stem>_p002.csv` ... |

`<stem>` is **`simulated_<id>` for made-up data and `untested_<kind>_<id>` for every real kind** (at most 40 characters). The viewer takes the group name from it (`Imported: simulated_demo_wave`), so made-up or untested data cannot pass for checked data: the group text carries *simulated* or *untested*. No file name holds a label, a participant code, a device name or an address.

**The label of a recording** (at most 60 characters; use a **participant code**, never a name) is stored in `session.json` and shown as a label. It is never part of a file name.

**How it is kept safe.**
- The raw record is **append-only**. Rows wait in memory and are written at most one second after they arrived, and the files are forced to the disk (`fsync`) at most five seconds after that. A closed window therefore loses at most about a second of rows and a power cut at most about six. A write that fails (a full disk, a drive that went away) never reaches a source's thread: the recording stops itself, says so in a plain sentence and keeps what it had.
- **A line is complete** when it ends with a line break, has exactly the right number of cells and every cell reads back. A last line cut in the middle is **left out**; so is a damaged line inside the file (counted, and said in the notes). A session whose summary still says "recording" while no recorder of this program owns it is listed as **interrupted**; if its heartbeat is at most 30 seconds old it is also marked "maybe still recording" (another GazeWake window may be writing it).
- **Rebuild** makes the files for the viewer again from the complete lines of the raw record and `gaps.csv`; it gives exactly the complete lines and the same bytes as the end of a recording. It is refused while the session records. **Rebuild rewrites the files in the session's `signals` folder: if that folder was given to GazeWake as a `signals` folder next to a recording, or with `--signals`, close GazeWake first.**
- **Disk.** A recording is not started with less than **500 MB** free (it says so in a sentence) and stops itself below **200 MB**. If the disk's free space cannot be found out, nothing is started.
- A hub listener hands every batch to the recorder, gaps first, then rows; a recorder that refuses never stops a source. One small thread (`gazewake-live-tick`, twice a second) runs the watchdog and the recorder's flush, fsync, heartbeat and disk check; it exists only while a recording runs. A recording is closed, with its files made, when GazeWake exits normally.

**The size of what is written.** A part is cut at the limits of the importer, with room to spare: **1,000,000 rows, 3,500,000 numbers (rows times channels) and 40 MB**, at most 999 parts per source. Every part parses with no skip note (`tests/test_live_recorder.py` runs wide and long made-up sessions through `signals.parse_signals`). A file may be larger than the browser likes: **the page loads every sample of every track of every recording of the run**, so a part of more than **1,000,000 numbers** (for example 100,000 rows of 10 channels, which is 500 seconds at 200 Hz) gets a note that the page may be slow. Shorter sessions or fewer channels load faster.

## 8. The tab

- **Banner** (always there, never closed) and one **card per source**: its state in plain words (for example *Receiving values.*, *Connected, but no values have arrived for a while.*, *The connection is down. GazeWake tries again after a short wait.* or *This source could not be started, or it can no longer go on.*), the measured and the said rate, the time since the last value, counts (values received, gaps, values missing, values not shown), **Start** and **Stop**, up to eight charts at a time (one strip per channel, one scale each, 30 seconds, 60 seconds or 5 minutes), a table of the latest values (the text version of the chart), and how the source connects (the sentence of section 5).
- **Record**: a label (a participant code), the sources to record (only running ones), **Start recording**, **Stop recording**, then the elapsed time, bytes saved, free disk and the plain sentence when space runs low or a write fails. Closing the page does not stop a recording; it stops when the button is pressed or GazeWake is closed.
- **Sessions**: the sessions on this PC, newest first (at most 200), an interrupted one with **Rebuild the files**, and for each source the names of the files for the viewer and what to do with them (section 9).
- **Back-off.** After a lost connection or a failed connect a source waits 1, 2, 4, 8 and then 10 seconds before it tries again (the count starts again only when rows have arrived). A failure that waiting cannot cure (a public address, a kind that is not set up, settings that are not usable) ends the run in the state *failed*.
- The page asks for new values **four times a second, only while the tab is the one on the screen**. It stops when another tab is chosen, when the drawer is closed and when the page is hidden. It keeps nothing in the browser's storage, makes no request of its own (`js/api.js` only), makes no markup from text and sends nothing to a device. Charts follow the colours of the viewer (light, dark and forced colours) and tell the lines apart by their dashes in forced colours.
- The ring behind a chart holds about **120 seconds** of a source's rate (at least 2,000 and at most 1,000,000 rows). A page that falls behind is told exactly how many rows it missed (`dropped_before`) and draws that as a break, never as a line across it.

## 9. Looking at a session next to a recording (the owner's recipe)

This is **owner-operated**: GazeWake must already have a recording to start, and the time shift is found by hand. To check this text, steps 1 to 4 were run once on this PC with made-up data: the simulated source was started, polled and recorded through the program's own routes, a made-up export was built with the script below, and the start command below was run (with two extra options, `--no-browser` and a port) and the viewer listed the track in the group `Imported: simulated_demo_wave` with the note quoted in step 4. **The clicks in the tab and the shift in the Alignment tab (step 5) were not tried**, and nobody has done any of this with a real device or a real recording.

1. **Switch it on and list a source.** `features.txt` with `live`, and a `live.json` with a simulated source (the first example of section 3). Start GazeWake the usual way **with a recording** (any export; a made-up one will do). Press **M**, choose **Live**.
2. **Record a session.** Press **Start** on the card, wait until it says *Receiving values*, type a label (for example `T01`), tick the source and press **Start recording**. After some seconds press **Stop recording**. The session appears under **Sessions** with the names of its files, for example `simulated_demo_wave.csv` and the group `Imported: simulated_demo_wave`. The summary is in `%LOCALAPPDATA%\GazeWake\live\sessions\<id>\session.json`; its `started_utc` and `started_ns` give the start. Close GazeWake.
3. **Build a made-up export whose start is close to the session's.** The live session is stamped with the PC's clock **now**; an export made on another day cannot overlap it, and a shift is limited to **3,600 seconds**. A developer helper makes a made-up export of any start time (its video is random bytes and will not play unless `GAZEWAKE_TEST_CLIP` names a made-up clip). Save this as `make_made_up_walk.py` **outside the repository**, set the three names at its top, and run it with `python -I -B -X utf8 make_made_up_walk.py`:

   ```python
   import json, sys
   REPO = r"<the folder of the GazeWake repository>"
   SESSION = r"%LOCALAPPDATA%\GazeWake\live\sessions\<the session id>"        # write the real folder here
   OUT = r"<a folder outside the repository>\made_up_walk.zip"
   sys.path.insert(0, REPO + r"\tests")
   import synthetic                                                            # the made-up export builder of the tests
   import os
   doc = json.loads(open(os.path.expandvars(SESSION) + r"\session.json", encoding="ascii").read())
   seconds = int((doc["ended_ns"] - doc["started_ns"]) / 1e9) + 30
   synthetic.build_export_zip(OUT, seconds=seconds, start_ns=doc["started_ns"] - 10 * 10**9)   # starts 10 s before the session
   ```

4. **Start GazeWake again with the export and the signals file.** In a command window in the GazeWake folder:

   ```
   Start_GazeWake.bat --zip "<folder>\made_up_walk.zip" --signals "%LOCALAPPDATA%\GazeWake\live\sessions\<id>\signals\simulated_demo_wave.csv"
   ```

   (`--signals` may be repeated and is used for every recording of the run. A session cut into parts has one file per part: give each, or the one you need.) The track appears in the side panel as `Imported: simulated_demo_wave`, and the viewer's own note (under *About the alignment* in the top bar) says `Signals imported from the file "simulated_demo_wave": 1 signal, <n> rows. Their times are used as given; use the Alignment tab to shift them.`
5. **Shift it in the Alignment tab.** The track's times are the PC's clock when the values arrived; the recording's times are the eye tracker's clock. Nobody has compared them. Type the shift in seconds (**at most 3,600 either way**) and look at the lines. If the times do not overlap the recording at all, the viewer says so: `The times in the file "<stem>" do not overlap this recording: they start <span> after the recording ends. Check the time zone (--signals-tz) and the unit of the time column.` (the time column of these files is in nanoseconds since 1970 and has no time zone, so a note like this means that the times of the export are far from the times of the session: build the export again with a start time closer to the session's). For a real walk the person finds the shift by an event both devices saw; GazeWake does not suggest one for these files.
6. **Clean up.** Delete the made-up export and, when the study allows it, the session folder. There is no button that deletes a session.

`tests/test_live_roundtrip.py` follows the same path in code with made-up data: a simulated sine through the hub's role, the recorder and the export, `signals.parse_signals`, `Session.open` with the file and the Alignment shift: **1,000 rows** in the no-gap case, and rows plus the gap row in the gap case, the `t_ms` of every row, the values, the group text and the shift applied exactly.

## 10. Not done (on purpose or not yet)

- **Starting GazeWake without a recording.** `cli.find_entries` refuses to start with none. A small change in `cli.py` (and an extra GET route) was proposed for the stimulus phase and this one; it **needs the owner's approval and was not built**. Until then a live session is recorded inside a normal run (the recipe above), and a PC that has no export yet needs a stand-in recording to start.
- **A Session lane.** The live values are not a lane of the viewer's own. A lane of their own needs a Session lane in the core, which is the owner's decision.
- **`csv_tail`** (a source that follows a growing CSV file). Not built: it would need an incremental parser tested against `signals.parse_signals`.
- **Sending anything to a device** (no `send_event` for an eye tracker, no command to a board, no outlet in the streaming layer).
- **Any statement that GazeWake works with a named device, product or package.** Not made anywhere. Each shim stays "unverified" until a person with the device has filled in the verification log above **and** the owner has approved a reviewed change to the table of the code.
- **Adding a source in the tab.** Sources come only from the hand-written `live.json`.
- **A download button.** The tab downloads nothing: the files stay in the session folder. A copy that you make yourself, for example to give a file to `--signals` on another PC, is yours to look after (`docs/DATA_POLICY.md`).
- **Timing checks of any real device.** No latency, jitter or drift of any real sensor, network or cable was measured.

## 11. How it was tested

All of it with **made-up data, manual clocks (no sleeps, no absolute timing threshold), loopback sockets and stand-in packages**; every expected number is worked out by hand or comes from an independent writer (`tests/live_oracle.py`), and the central checks also run on **mutated copies** of the code, each of which must fail.

- `tests/test_live.py` (126 tests): the table of what is verified, the anchored clock (a fake wall clock that changes every 15.625 ms: 2,000 rows at 200 Hz for 10 seconds, strictly increasing, exact `repaired` counts, and a control in which the viewer's reader drops rows when stamps repeat), the stream rules and gaps (a fault plan with ground truth: a dropped block, a three-second stall, duplicates, out-of-order rows, non-finite values and a disconnect; jitter of 20 % creates no gap), the ring and its cursors, `live.json`, the network guard (about 30 inputs), and the gap row through `signals.parse_signals` and `tracks.js`.
- `tests/test_live_hub.py` (78), `tests/test_live_sources.py` (69, with real loopback sockets), `tests/test_live_recorder.py` (71: a folder copied in the middle of a write, the last line cut, listed as interrupted, rebuild; no file outside the live folder; the disk thresholds; wide and long sessions), `tests/test_live_roundtrip.py` (14), `tests/test_live_routes.py` (67, a real in-process server: Host, Origin, content type, size, method with `Allow`, an unknown id that is not a 404, the cursors over HTTP, no path, address, port or device name in any answer), `tests/test_live_adapters.py` (46, stand-in packages: `sys.modules[name] = None` gives "not set up", scripted inputs of every adapter including the standard heart-rate examples), `tests/test_live_dormant.py` (39: fresh `python -I` processes, the switch by environment variable and by `features.txt`, the page files, and about a hundred older routes compared byte for byte), `tests/test_live_js_guard.py` (25), the validators `tests/contract_live.py` and the oracle `tests/live_oracle.py`.
- Browser (Edge, made-up clip, no absolute timing threshold because headless Edge draws with software): `tools/selftest_live.py` with the page's cases `web/selftest/live_cases.js`. The tab is absent unless enabled, polling stops in `onHide`, the banner is there, a drop is a break in the line, dark and forced colours, an accelerated-clock soak with bounded memory.
- **What the tests cannot say:** anything about a real device, a real network, a real cable or a real package, and anything about the PC clock against an eye tracker's clock.

## 12. Where the files are

| Part | Files |
|---|---|
| the pure core: rows, clocks, gaps, rings, `live.json`, the guard, the table of what is verified | `gazewake/live.py` |
| the hub: one thread per started source, back-off, watchdog | `gazewake/live_hub.py` |
| the sources: made-up data, lines over TCP | `gazewake/live_sources.py` |
| the shims for packages the owner installs | `gazewake/live_adapters.py` |
| the recorder: the folder of a session, the raw record, the files for the viewer, rebuild | `gazewake/live_recorder.py` |
| the routes | `gazewake/api_live.py` |
| the tab | `gazewake/web/js/live.js`, `gazewake/web/css/live.css` |
