"""A very small Chrome DevTools Protocol client (standard library only) to drive a headless Microsoft Edge for the browser checks that a page cannot make
about itself: real key events with auto-repeat, reloading the page, the "Leave site?" question, a forced-colors (Windows high contrast) screen, exact
window sizes and display scaling, screenshots.

    with Edge(edge_path) as edge:                    # starts headless Edge with a throw-away profile, stops it (by its own process id) afterwards
        page = edge.new_page("http://127.0.0.1:8750/t/<token>/")
        page.evaluate("document.title")
        page.set_viewport(1366, 600, scale=1.25)
        page.emulate({"prefers-color-scheme": "dark", "forced-colors": "active"})
        page.key("a", code="KeyA", repeat=False)     # a real key press as the browser itself sees it (auto-repeat: repeat=True)
        page.key("Backspace")                        # the named keys know their virtual-key code and `code` (Enter, Escape, Backspace, the arrows ...)
        page.click_at(120, 80)                       # a real click (count=2: a double click); page.drag(x0, y0, x1, y1) a real press - move - release
        page.set_dpr(2)                              # display scaling only, the window keeps its size (set_viewport sets both; clear_viewport undoes it)
        page.screenshot("out.png")

Only messages of the loopback DevTools port are exchanged; nothing leaves the PC. The module needs no package.
"""
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

# Windows virtual-key codes of the keys that are not a letter or digit (the browser needs them to treat the event as that key: event.keyCode, and the
# default actions such as deleting a character or moving the caret). The key is named as event.key names it. Letters and digits are their own code.
VIRTUAL_KEYS = {"Backspace": 8, "Tab": 9, "Enter": 13, "Escape": 27, " ": 32, "PageUp": 33, "PageDown": 34, "End": 35, "Home": 36,
                "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, "Insert": 45, "Delete": 46}
_TEXT_OF_KEY = {"Enter": chr(13)}                                   # a key that carries text although it is not one character (the browser then also sends keypress)
# One-character keys that are neither a letter nor a digit, as the Windows code of the key that carries them on a US keyboard (a shifted character has the code of its
# unshifted key: "(" is Shift+9). Without this table ord() would give "." the code 46, which is Delete, "-" 45 (Insert), "," 44 (Print Screen) and "(" 40 (ArrowDown).
_PUNCTUATION_KEYS = {";": 186, ":": 186, "=": 187, "+": 187, ",": 188, "<": 188, "-": 189, "_": 189, ".": 190, ">": 190, "/": 191, "?": 191, "`": 192, "~": 192,
                     "[": 219, "{": 219, "\\": 220, "|": 220, "]": 221, "}": 221, "'": 222, '"': 222,
                     ")": 48, "!": 49, "@": 50, "#": 51, "$": 52, "%": 53, "^": 54, "&": 55, "*": 56, "(": 57}


def virtual_key(key: str) -> int:
    """The Windows virtual-key code of `key` (as event.key names it); 0 for a key this table does not know (a letter of another alphabet ...)."""
    if key in VIRTUAL_KEYS:
        return VIRTUAL_KEYS[key]
    if len(key) == 1 and key.isascii():
        return ord(key.upper()) if key.isalnum() else _PUNCTUATION_KEYS.get(key, 0)
    return 0


def key_code(key: str) -> str:
    """The physical-key name (event.code) of `key` on a US keyboard, "" when unknown: "a" -> "KeyA", "5" -> "Digit5", " " -> "Space", "Enter" -> "Enter"."""
    if key == " ":
        return "Space"
    if key in VIRTUAL_KEYS:
        return key
    if len(key) == 1 and key.isascii() and key.isalpha():
        return "Key" + key.upper()
    if len(key) == 1 and key.isdigit():
        return "Digit" + key
    return ""


class CdpError(RuntimeError):
    pass


class _WebSocket:
    """Client side of RFC 6455, only what the DevTools protocol needs: text messages, no extensions."""

    def __init__(self, host: str, port: int, path: str, timeout: float = 30.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CdpError("the browser closed the DevTools connection while it was being opened")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CdpError("the browser refused the DevTools connection")
        self.buffer = head.split(b"\r\n\r\n", 1)[1]

    def send(self, text: str) -> None:
        data = text.encode("utf-8")
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x81])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CdpError("the browser closed the DevTools connection")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def receive(self, timeout: float | None = None) -> str | None:
        """The next text message, or None when `timeout` seconds pass without one."""
        self.sock.settimeout(timeout)
        message = b""
        try:
            while True:
                b0, b1 = self._read(2)
                opcode, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._read(8))[0]
                payload = self._read(n)
                if opcode == 8:
                    raise CdpError("the browser closed the DevTools connection")
                if opcode in (9, 10):
                    continue
                message += payload
                if b0 & 0x80:
                    return message.decode("utf-8")
        except socket.timeout:
            return None

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Page:
    def __init__(self, edge: "Edge", target_id: str, ws: _WebSocket):
        self.edge, self.target_id, self.ws = edge, target_id, ws
        self._id = 0
        self.events: list[dict] = []                       # every event the page sent, in order (dialogs, console, ...)
        self.dialog: dict | None = None
        self._buttons = 0                                  # mouse buttons held down by mouse_down() (1 = the left one), so that mouse_move() reports a drag
        for domain in ("Page", "Runtime", "Log"):
            self.call(f"{domain}.enable")

    # ---- protocol
    def call(self, method: str, params: dict | None = None, timeout: float = 30.0, wait: bool = True) -> dict:
        """Send a command and (unless wait=False) wait for its answer. wait=False is for a command that may be held up by a dialog of the page
        ("Leave site?" while reloading): collect the events afterwards with pump()."""
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        if not wait:
            return {}
        end = time.time() + timeout
        while time.time() < end:
            raw = self.ws.receive(max(0.05, end - time.time()))
            if raw is None:
                continue
            msg = json.loads(raw)
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CdpError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})
            self._event(msg)
        raise CdpError(f"{method}: no answer within {timeout} s" + (f" (a dialog is open: {self.dialog})" if self.dialog else ""))

    def _event(self, msg: dict) -> None:
        if "method" not in msg:
            return
        self.events.append(msg)
        if msg["method"] == "Page.javascriptDialogOpening":
            self.dialog = msg["params"]
        elif msg["method"] == "Page.javascriptDialogClosed":
            self.dialog = None

    def pump(self, seconds: float = 0.2) -> None:
        """Collect events for a while (a page that is busy reloading answers late)."""
        end = time.time() + seconds
        while time.time() < end:
            raw = self.ws.receive(max(0.02, end - time.time()))
            if raw:
                self._event(json.loads(raw))

    # ---- page
    def navigate(self, url: str, wait: float = 20.0) -> None:
        self.events = [e for e in self.events if e["method"] != "Page.loadEventFired"]
        self.call("Page.navigate", {"url": url})
        self.wait_loaded(wait)

    def reload(self, wait: float = 20.0) -> None:
        self.events = [e for e in self.events if e["method"] != "Page.loadEventFired"]
        self.call("Page.reload")
        self.wait_loaded(wait)

    def wait_loaded(self, wait: float = 20.0) -> None:
        end = time.time() + wait
        while time.time() < end:
            self.pump(0.1)
            if any(e["method"] == "Page.loadEventFired" for e in self.events):
                self.events = [e for e in self.events if e["method"] != "Page.loadEventFired"]
                return
        raise CdpError("the page did not finish loading")

    def evaluate(self, expression: str, await_promise: bool = False, timeout: float = 30.0):
        r = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": await_promise}, timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise CdpError(f"script error: {d.get('exception', {}).get('description') or d.get('text')}")
        return r["result"].get("value")

    def wait_for(self, expression: str, timeout: float = 15.0, every: float = 0.1):
        """Evaluate `expression` until it is truthy; returns its value."""
        end = time.time() + timeout
        last = None
        while time.time() < end:
            last = self.evaluate(expression)
            if last:
                return last
            time.sleep(every)
        raise CdpError(f"timed out waiting for: {expression} (last value {last!r})")

    def set_viewport(self, width: int, height: int, scale: float = 1.0) -> None:
        """The page area becomes exactly width x height CSS pixels at display scaling `scale` (1.25 = 125 %)."""
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False})

    def set_dpr(self, scale: float) -> None:
        """Only the display scaling changes (window.devicePixelRatio = `scale`); the page area keeps the size it has (width/height 0 = no override of the size).
        Note that a page whose CSS size does not change gets no resize event from this: it has to be made to look again (tell it, or change the size too)."""
        self.call("Emulation.setDeviceMetricsOverride", {"width": 0, "height": 0, "deviceScaleFactor": scale, "mobile": False})

    def clear_viewport(self) -> None:
        """Back to the real window size and display scaling (undoes set_viewport and set_dpr)."""
        self.call("Emulation.clearDeviceMetricsOverride")

    def window_metrics(self) -> dict:
        """What the page itself sees: {"w": innerWidth, "h": innerHeight, "dpr": devicePixelRatio} (CSS pixels)."""
        return self.evaluate("({w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio})")

    def emulate(self, features: dict[str, str]) -> None:
        """Media features such as {"prefers-color-scheme": "dark", "forced-colors": "active"}."""
        self.call("Emulation.setEmulatedMedia", {"features": [{"name": k, "value": v} for k, v in features.items()]})

    def screenshot(self, path: str) -> None:
        data = self.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})["data"]
        with open(path, "wb") as f:
            f.write(base64.b64decode(data))

    # ---- input as the browser receives it from the keyboard
    def key(self, key: str, code: str = "", repeat: bool = False, modifiers: int = 0) -> None:
        """One key press (down + up) as the browser gets it from the keyboard. `key` is named as event.key names it ("a", "Enter", "Backspace", "ArrowLeft" ...;
        VIRTUAL_KEYS lists the named ones); `code` (event.code) is worked out from the key when it is left out (key_code). `repeat` marks the down event as an
        auto-repeat (a key held down); modifiers: 1 Alt, 2 Ctrl, 4 Meta, 8 Shift. A one-character key also carries its text, as a typing key does, and so
        does Enter (the browser then also sends keypress, which is what presses a focused button)."""
        vk = virtual_key(key)
        base = {"key": key, "code": code or key_code(key), "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": modifiers}
        down = dict(base, type="keyDown", autoRepeat=repeat)
        text = _TEXT_OF_KEY.get(key, key if len(key) == 1 else "")
        if text and not (modifiers & 6):
            down["text"] = text
        self.call("Input.dispatchKeyEvent", down)
        self.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))

    def key_hold(self, key: str, code: str, repeats: int, gap: float = 0.03) -> None:
        """A key held down: one key-down, then `repeats` auto-repeat key-downs `gap` seconds apart, then the key-up."""
        vk = virtual_key(key)
        base = {"key": key, "code": code or key_code(key), "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "text": key if len(key) == 1 else ""}
        self.call("Input.dispatchKeyEvent", dict(base, type="keyDown", autoRepeat=False))
        for _ in range(repeats):
            time.sleep(gap)
            self.call("Input.dispatchKeyEvent", dict(base, type="keyDown", autoRepeat=True))
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code or key_code(key), "windowsVirtualKeyCode": vk})

    # ---- the mouse. Coordinates are page coordinates in CSS pixels (not device pixels, whatever the display scaling is).
    def mouse_move(self, x: float, y: float) -> None:
        """The pointer moves to (x, y). While mouse_down() holds the left button, this is a drag step: the events carry button "left" and buttons 1."""
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "left" if self._buttons else "none", "buttons": self._buttons})

    def mouse_down(self, x: float, y: float, count: int = 1) -> None:
        """The left button goes down at (x, y) (`count` = the click count the browser reports: 2 for the second press of a double click)."""
        self._buttons = 1
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": count})

    def mouse_up(self, x: float, y: float, count: int = 1) -> None:
        """The left button goes up at (x, y)."""
        self._buttons = 0
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": count})

    def click_at(self, x: float, y: float, count: int = 1) -> None:
        """A real mouse click at page coordinates (CSS pixels): the pointer arrives, the button goes down and up. count=2 is a double click (a second press and
        release with click count 2 follows at once, so the browser sends dblclick)."""
        self.mouse_move(x, y)
        for n in range(1, count + 1):
            self.mouse_down(x, y, n)
            self.mouse_up(x, y, n)

    def drag(self, x0: float, y0: float, x1: float, y1: float, steps: int = 8, pause: float = 0.0) -> None:
        """A real drag with the left button: the pointer arrives at (x0, y0), the button goes down, the pointer moves to (x1, y1) in `steps` equal steps (the last
        exactly on the end point; `pause` seconds between steps), the button goes up there."""
        self.drag_path([(x0, y0), (x1, y1)], steps, pause)

    def drag_path(self, points: list[tuple[float, float]], steps: int = 8, pause: float = 0.0) -> None:
        """Like drag(), through several points: press on the first, `steps` moves along each straight leg (the last exactly on the leg's end), release on the last.
        The button is released even when a call fails halfway."""
        if len(points) < 2 or steps < 1:
            raise ValueError("a drag needs at least two points and one step")
        x, y = points[0]
        self.mouse_move(x, y)
        self.mouse_down(x, y)
        try:
            for nx, ny in points[1:]:
                for k in range(1, steps + 1):
                    self.mouse_move(nx if k == steps else x + (nx - x) * k / steps, ny if k == steps else y + (ny - y) * k / steps)
                    if pause:
                        time.sleep(pause)
                x, y = nx, ny
        finally:
            self.mouse_up(x, y)

    def click(self, selector: str, text: str | None = None) -> None:
        """A real mouse click in the middle of the first element matching `selector` (and, when given, having exactly this text)."""
        pos = self.evaluate("""(() => { const want = %s; const e = [...document.querySelectorAll(%s)].find((n) => want === null || n.textContent.trim() === want);
            if (!e) return null; e.scrollIntoView({block: 'nearest'}); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()""" % (json.dumps(text), json.dumps(selector)))
        if not pos:
            raise CdpError(f"nothing to click: {selector} {text or ''}")
        self.click_at(pos[0], pos[1])

    def allow_downloads(self, folder: str) -> None:
        """Downloads are saved into `folder` (events Page.downloadWillBegin / Page.downloadProgress tell about them)."""
        self.call("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": folder})

    def bring_to_front(self) -> None:
        """Make this page the visible tab (the others become hidden)."""
        self.edge._json(f"/json/activate/{self.target_id}")

    def accept_dialog(self, accept: bool = True) -> None:
        self.call("Page.handleJavaScriptDialog", {"accept": accept})
        self.dialog = None

    def close(self) -> None:
        try:
            self.call("Page.close", timeout=5)
        except CdpError:
            pass
        self.ws.close()


class Edge:
    """Headless Microsoft Edge with a throw-away profile; only the process started here is ever stopped."""

    def __init__(self, path: str | None = None, extra: list[str] | None = None, gpu: bool = False):
        self.path = path or next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None)
        if not self.path:
            raise CdpError("Microsoft Edge was not found")
        self.profile = tempfile.mkdtemp(prefix="gazewake_cdp_")
        self.extra = extra or []
        self.gpu = gpu
        self.proc: subprocess.Popen | None = None
        self.port = 0

    def __enter__(self) -> "Edge":
        cmd = [self.path, "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio",
               "--autoplay-policy=no-user-gesture-required", f"--user-data-dir={self.profile}", "--remote-debugging-port=0", "--remote-allow-origins=*",
               "about:blank", *self.extra]
        if not self.gpu:
            cmd.insert(2, "--disable-gpu")
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = os.path.join(self.profile, "DevToolsActivePort")
        end = time.time() + 30
        while time.time() < end and not os.path.exists(port_file):
            if self.proc.poll() is not None:
                raise CdpError("Edge stopped at once")
            time.sleep(0.1)
        if not os.path.exists(port_file):
            raise CdpError("Edge did not open its DevTools port")
        time.sleep(0.2)
        self.port = int(open(port_file, encoding="utf-8").read().split()[0])
        return self

    def _json(self, path: str, method: str = "GET"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode("utf-8")
        try:
            return json.loads(raw or "null")
        except ValueError:
            return raw                                   # e.g. "Target activated"

    def new_page(self, url: str = "about:blank") -> Page:
        t = self._json("/json/new?about:blank", "PUT")
        ws = _WebSocket("127.0.0.1", self.port, t["webSocketDebuggerUrl"].split(str(self.port), 1)[1])
        page = Page(self, t["id"], ws)
        if url != "about:blank":
            page.navigate(url)
        return page

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                pass
        for _ in range(12):
            shutil.rmtree(self.profile, ignore_errors=True)
            if not os.path.exists(self.profile):
                break
            time.sleep(0.5)
