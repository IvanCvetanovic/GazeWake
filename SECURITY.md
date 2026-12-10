# Security policy

## Reporting a vulnerability

Please report a security problem **privately**, with GitHub's private vulnerability reporting: open the **Security** tab of this repository and choose **Report a vulnerability**. Please do not open a public issue, a pull request or a discussion for it.

Private vulnerability reporting is a setting that the maintainer of the repository switches on. If you do not see the button **Report a vulnerability**, it is not switched on yet: use the bug report form of the issue tracker, give it the title "security report" and **no details at all**, and ask for a private way to send them.

In your report, please give: what you found, the steps to see it happen, which version or commit you used, and what you think an attacker could do. **Reproduce it on made-up data. Never send or attach a recording, a screenshot of real video, real identifiers or real coordinates**, not even to us; see [CONTRIBUTING.md](CONTRIBUTING.md).

GazeWake has no release schedule. Only the newest state of the repository is supported, and fixes go into it. Nothing here is a promise of how quickly a report is answered.

## How GazeWake is meant to be safe (the threat model)

GazeWake runs on one PC and is used by the person who sits at it. It handles recordings of people, so the design keeps everything on that PC and keeps other programs and web pages out:

- **Loopback only.** The server listens on `127.0.0.1` and refuses to share its port with another program. It cannot be reached from another computer.
- **A secret address.** Every address starts with `/t/<a random secret>/`. The secret is made when GazeWake starts, is new at every start and is not written to disk. A web page on the internet cannot guess it.
- **No login, on purpose.** There is no user name or password, and no HTTPS, because only the person at the PC is meant to reach the server and the secret address is the key. The address is shown in the window GazeWake opens and is given to the browser, so it is also in that browser's history: anyone who can read the screen, the browser history or the processes of the same Windows user can open GazeWake.
- **Checks on every request.** The `Host` header must be this server's own (a protection against DNS rebinding); a write needs the content type `application/json` and an `Origin` that is absent or the server's own; there are no CORS headers; HTML pages carry a strict content security policy, and every answer carries `no-store`, `nosniff`, a same-origin resource policy and a referrer policy that sends nothing (the app page sends only its origin, never the secret address). Optional features read the body of a write request before they do anything.
- **No paths from the address.** Recordings are addressed by an opaque random id, never by a path taken from the URL; static files are served from a whitelist of plain names (no `..`, no drive letters, no alternate data streams, no Windows device names); error answers are short sentences without paths, ids or internal details.
- **Nothing is uploaded.** GazeWake opens no connection of its own, except: the optional map background (in the browser viewer the *browser* asks OpenStreetMap for pictures, only after the person switched it on; the desktop app `gazewake_qt`, which is in the repository only, asks for them itself while its street map is switched on), the optional Live part (when switched on: devices that the owner of the PC configured on the local network; a host written as a name is looked up through the PC's name service, which may ask the network's DNS server; and the packages `pylsl` and `pupil_labs`, which the owner installs and GazeWake does not ship, open their own sockets and may listen on the local network to find devices, which GazeWake's own checks do not cover), and a separate program that the owner of the PC installs for the optional Face part (GazeWake starts it but cannot control it). The desktop app judges the text of a recording zip's path before it asks anything of the disk (shown by tests with a made-up host name, not tried on a real network), but it does not check at all whether the place chosen for the marks CSV, a file given with `--settings` or the self test's `--out-dir` is on a network (`docs/DATA_POLICY.md`).
- **The desktop app is another front end.** `gazewake_qt` is in the repository only (the release zip and the installer are built without it) and needs PySide6, and PyAV for one of its two video players, which the person installs. It opens no server and no port and starts no program, so the points above about the server, the secret address and the headers are about the browser viewer only. What the desktop app reads and writes (it can also copy files into a study folder when a person asks) and its one connection of its own, the street map in the previous point, are in `docs/DATA_POLICY.md`.
- **Optional features stay silent when they are off.** Stimulus, Live, Voice and Face have no route, no tab and no file unless the owner of the PC has switched them on in a file or an environment variable that only that owner writes.

`docs/DATA_POLICY.md` lists every file GazeWake reads and writes, and the tests (`tests/test_security.py` for host, origin, token, body size and port sharing; `tests/test_routes.py` and others for the response headers) test the rules above.

## What counts as a vulnerability

For example:

- a web page open in the person's browser, or a program on the network, that can read, change or delete data through the server **without knowing the secret address** (cross-origin or DNS-rebinding access, a request that skips the `Host` or `Origin` check, a write that does not read its body first);
- the secret address leaking: into another site (a `Referer`), a log, an error message, a file on disk or the console of another process;
- the server listening on anything but the loopback address;
- reading or writing a file outside what GazeWake is meant to use (a path trick in a request, a crafted zip, CSV, GPS, signals, questionnaire or survey file, a crafted note or label), or a crafted file that runs script in the viewer, runs code, or makes the program use all the memory or disk;
- a request that reaches an optional feature that is switched off, or that starts a program or reads a face or sound file without the confirmation the feature demands;
- a way for GazeWake itself to make a network connection that its documents say it does not make;
- real personal data (a recording, real identifiers, real coordinates, a real person's name) in this repository or in a release file. Please report that privately as well; a public issue would spread it.

## What does not count

- Anything that needs the attacker to run code as the same Windows user already, to read that user's screen, browser history or process list, or to change files in the GazeWake folder or the data folder.
- The behaviour of a program that the owner of a PC installs for the optional Face part, and of the packages the optional Live part can import: they are separate programs and packages that GazeWake does not ship and cannot sandbox (the documents say so). A problem in how GazeWake starts or talks to them can count.
- The absence of a login or of HTTPS on the loopback address (see above), and a person with access to the recordings being able to read them: the browser viewer only reads them, and the desktop app can also copy them into a study folder when a person asks (`docs/DATA_POLICY.md`).
- Problems in Python, Windows, a web browser, OpenStreetMap or Leaflet itself, or, for the desktop app, in PySide6, Qt, PyAV or FFmpeg (please report them to their maintainers; a way that GazeWake makes a problem in them worse can count).
- Slowness or a failure on a very large or damaged file that is reported in plain words and does no harm.
- A scanner's output without a demonstration.

## After a report

If a report is accepted, a fix is made and tested on made-up data, and the reporter is told when it is in the repository. You may ask to be named in the change notes.
