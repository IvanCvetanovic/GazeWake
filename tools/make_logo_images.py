"""Make the pictures of the project from assets/logo.svg with headless Microsoft Edge (standard library only, through tools/cdp.py).

    python -I -B -X utf8 tools/make_logo_images.py [--out FOLDER] [--svg FILE] [--edge PATH] [--lock-dir FOLDER] [--min-free-gb 3] [--keep-raw FOLDER]

Writes into assets/build/ (or --out). That folder is git-ignored on purpose: a PNG or an ICO is a binary file, the commit hook (tools/check_staged.py, rule 4) refuses
binary files, and the README shows only the SVG. The pictures are for people to look at and to upload by hand (the social preview of a repository, a favicon):
    logo_1024.png  logo_512.png  logo_256.png  logo_128.png   the logo with transparent corners
    favicon.ico                                                PNG pictures of 16, 32, 48 and 256 pixels in one ICO file
    social_preview.png                                         1280 x 640: the logo on the dark-blue background, the name and a one-line tagline
Nothing is read but the SVG, nothing is written but those six files, and no network is used: the page is a data: address that is built here from the text of the
SVG, and Edge runs with a throw-away profile (tools/cdp.py). The run checks what it made (the sizes, the transparent corners, the opaque middle, the entries of the
ICO) before it writes anything; it stops with a sentence and writes nothing when a check fails.

--lock-dir FOLDER: a folder that is created for the time Edge runs and removed afterwards; while it exists the run waits (30 seconds, tries again), so that two browser
runs never overlap on a PC with little memory. --min-free-gb: the run stops before it starts Edge when less memory than this is free (Windows; 0 switches it off).
Exit code 0 = made, 1 = not made (a sentence says why), 2 = bad command line."""
import argparse
import base64
import contextlib
import os
import struct
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOGO_SIZES = (1024, 512, 256, 128)                    # the PNG files
ICON_SIZES = (16, 32, 48, 256)                         # the pictures inside favicon.ico
SOCIAL = (1280, 640)
PAGE = 1100                                            # Edge's window while a logo is drawn (the logo sits in its top-left corner and is cut out): a small window is not reliable
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TAGLINE = "A free, local viewer for recorded walks"                  # one line, in plain words
FOOTER = "Preview, not validated on real recordings"


class LogoError(Exception):
    """A sentence for the person who ran the tool."""


# ---------------------------------------------------------------------------------------------------------------- PNG: read a few pixels
def png_header(data: bytes) -> tuple[int, int]:
    """(width, height) of a PNG file that is 8-bit RGB or RGBA and not interlaced (what Edge writes); LogoError, saying what was found, for anything else."""
    if data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        raise LogoError("a picture that Edge made is not a PNG file")
    width, height, depth, colour, _compression, _filter, interlace = struct.unpack(">IIBBBBB", data[16:29])
    if depth != 8 or colour not in (2, 6) or interlace != 0:
        raise LogoError(f"a PNG that Edge made has bit depth {depth}, colour type {colour} and interlace {interlace}; this tool reads only 8-bit RGB and RGBA (types 2 and 6) without interlacing")
    return width, height


def png_pixels(data: bytes, wanted: list[tuple[int, int]]) -> list[tuple[int, int, int, int]]:
    """The (red, green, blue, alpha) of the pixels (x, y) in `wanted` (alpha 255 for a picture without an alpha channel). Only the rows up to the last wanted one are unfiltered."""
    width, height = png_header(data)
    bytes_per_pixel = 4 if data[25] == 6 else 3
    last = max(y for _x, y in wanted)
    if last >= height or any(not 0 <= x < width or y < 0 for x, y in wanted):
        raise LogoError("a pixel that was asked for lies outside the picture")
    idat, pos = [], 8
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IDAT":
            idat.append(data[pos + 8:pos + 8 + length])
        pos += 12 + length
    raw = zlib.decompress(b"".join(idat))
    stride = width * bytes_per_pixel
    rows: dict[int, bytes] = {}
    prev = bytes(stride)
    step = bytes_per_pixel
    for y in range(last + 1):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if len(line) != stride:
            raise LogoError("a PNG that Edge made is cut short")
        for i in range(stride):
            a = line[i - step] if i >= step else 0
            b = prev[i]
            c = prev[i - step] if i >= step else 0
            if kind == 0:
                add = 0
            elif kind == 1:
                add = a
            elif kind == 2:
                add = b
            elif kind == 3:
                add = (a + b) // 2
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                add = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            else:
                raise LogoError("a PNG that Edge made has a row filter that is not known")
            line[i] = (line[i] + add) & 255
        prev = bytes(line)
        rows[y] = prev
    out = []
    for x, y in wanted:
        px = rows[y][x * step:x * step + step]
        out.append((px[0], px[1], px[2], px[3] if step == 4 else 255))
    return out


# ---------------------------------------------------------------------------------------------------------------- ICO: pack and read
def pack_ico(images: dict[int, bytes]) -> bytes:
    """A .ico file whose pictures are PNG files (size in pixels -> PNG bytes). A size of 256 is written as 0, as the format wants."""
    sizes = sorted(images)
    out = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        if not 1 <= size <= 256:
            raise LogoError("a picture in an ICO file can be 1 to 256 pixels")
        png = images[size]
        out += struct.pack("<BBBBHHII", size & 255, size & 255, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    return out + b"".join(images[s] for s in sizes)


def read_ico(data: bytes) -> dict[int, bytes]:
    """size in pixels -> PNG bytes of every picture in an ICO file (the inverse of pack_ico)."""
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    if (reserved, kind) != (0, 1):
        raise LogoError("favicon.ico has no ICO header")
    out = {}
    for i in range(count):
        w, h, _colours, _res, _planes, _bpp, size, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
        if w != h or offset + size > len(data):
            raise LogoError("an entry of favicon.ico is not square or lies outside the file")
        out[w or 256] = data[offset:offset + size]
    return out


# ---------------------------------------------------------------------------------------------------------------- checks of what was made
def check_pictures(logos: dict[int, bytes], ico: bytes, social: bytes) -> list[str]:
    """Plain sentences for everything that is wrong (empty list: the pictures are as they should be)."""
    problems = []
    for size, data in logos.items():
        if png_header(data) != (size, size):
            problems.append(f"logo_{size}.png is not {size} x {size} pixels")
    top = logos[1024]
    for (x, y), px in zip([(0, 0), (1023, 0), (512, 40)], png_pixels(top, [(0, 0), (1023, 0), (512, 40)])):
        wanted = 255 if (x, y) == (512, 40) else 0
        if px[3] != wanted:
            problems.append(f"logo_1024.png: the pixel ({x}, {y}) has alpha {px[3]}, expected {wanted} (corners must be transparent, the picture opaque)")
    small = logos[128]
    for (x, y), px in zip([(0, 127), (127, 127), (64, 64)], png_pixels(small, [(0, 127), (127, 127), (64, 64)])):
        wanted = 255 if (x, y) == (64, 64) else 0
        if px[3] != wanted:
            problems.append(f"logo_128.png: the pixel ({x}, {y}) has alpha {px[3]}, expected {wanted}")
    pictures = read_ico(ico)
    if sorted(pictures) != sorted(ICON_SIZES):
        problems.append(f"favicon.ico holds the sizes {sorted(pictures)}, expected {sorted(ICON_SIZES)}")
    for size, data in pictures.items():
        if png_header(data) != (size, size):
            problems.append(f"the {size} pixel picture in favicon.ico is not {size} x {size} pixels")
    if png_header(social) != SOCIAL:
        problems.append(f"social_preview.png is not {SOCIAL[0]} x {SOCIAL[1]} pixels")
    else:
        r, g, b, a = png_pixels(social, [(8, 8)])[0]
        if a != 255 or max(r, g, b) > 90:
            problems.append("social_preview.png: the corner is not the opaque dark-blue background")
    return problems


# ---------------------------------------------------------------------------------------------------------------- pages
def logo_markup(svg: str) -> str:
    text = svg.strip()
    if not text.startswith("<svg") or "<script" in text.lower():
        raise LogoError("the logo file is not a plain <svg> element (or it holds a script)")
    return text


def logo_page(svg: str, size: int) -> str:
    return ("<!doctype html><meta charset=\"utf-8\"><style>html,body{margin:0;padding:0;background:transparent;overflow:hidden}"
            f"#box{{width:{size}px;height:{size}px}}#box svg{{display:block;width:100%;height:100%}}</style><div id=\"box\">{logo_markup(svg)}</div>")


def social_page(svg: str) -> str:
    return ("<!doctype html><meta charset=\"utf-8\"><style>"
            "html,body{margin:0;padding:0;overflow:hidden}"
            "body{width:1280px;height:640px;background:linear-gradient(135deg,#0a1322 0%,#16294a 100%);color:#eef3fb;font-family:'Segoe UI',system-ui,sans-serif;"
            "display:flex;align-items:center;gap:56px;padding:0 96px;box-sizing:border-box}"
            "#mark{flex:none;width:320px;height:320px}#mark svg{display:block;width:100%;height:100%}"
            "h1{margin:0;font-size:96px;font-weight:700;letter-spacing:-1px;line-height:1}"
            "#tag{font-size:36px;margin-top:24px;color:#b9c7dd;line-height:1.35;white-space:nowrap}"
            "#foot{font-size:24px;margin-top:28px;color:#ff9a4d;white-space:nowrap}</style>"
            f"<div id=\"mark\">{logo_markup(svg)}</div><div><h1>GazeWake</h1><div id=\"tag\">{TAGLINE}</div><div id=\"foot\">{FOOTER}</div></div>")


# ---------------------------------------------------------------------------------------------------------------- the machine
def free_memory_gb() -> float | None:
    """Free physical memory in GB, or None when it cannot be told (not Windows)."""
    if os.name != "nt":
        return None
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return status.ullAvailPhys / 2 ** 30


@contextlib.contextmanager
def edge_lock(folder: str | None, wait_s: float = 30.0, tries: int = 40):
    """Create `folder` (it must not exist: that is the lock), keep it while the block runs, remove it afterwards - also after an error."""
    if not folder:
        yield
        return
    for attempt in range(tries):
        try:
            os.mkdir(folder)
            break
        except FileExistsError:
            if attempt == tries - 1:
                raise LogoError(f"another browser run holds the lock {folder} (waited {int(wait_s * tries)} seconds). Nothing was made.") from None
            time.sleep(wait_s)
        except OSError as e:
            raise LogoError(f"the lock folder {folder} cannot be made ({e.__class__.__name__}). Nothing was made.") from None
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(folder)


def render(svg: str, edge_path: str | None, keep_raw: Path | None = None) -> tuple[dict[int, bytes], dict[int, bytes], bytes]:
    """(logos, icon pictures, social preview) as PNG bytes, drawn by one headless Edge. With `keep_raw` the pictures are also saved there as Edge drew them (raw_<size>.png), before any check."""
    sys.path.insert(0, str(HERE))
    import cdp                                                                      # noqa: E402  (tools/cdp.py; under python -I the folder of the script is not on the path)

    def capture(page, html: str, width: int, height: int, window: tuple[int, int]) -> bytes:
        """The top-left width x height pixels of `html`, shown in a window of the size `window`, as PNG bytes."""
        page.call("Emulation.setDeviceMetricsOverride", {"width": window[0], "height": window[1], "deviceScaleFactor": 1, "mobile": False})
        page.navigate("data:text/html;base64," + base64.b64encode(html.encode("utf-8")).decode("ascii"))
        page.evaluate("document.fonts.ready.then(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))", await_promise=True)
        shot = page.call("Page.captureScreenshot", {"format": "png", "fromSurface": True, "captureBeyondViewport": False,
                                                    "clip": {"x": 0, "y": 0, "width": width, "height": height, "scale": 1}})
        return base64.b64decode(shot["data"])

    try:
        with cdp.Edge(edge_path, extra=["--hide-scrollbars"]) as edge:
            page = edge.new_page()
            page.call("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
            drawn = {size: capture(page, logo_page(svg, size), size, size, (PAGE, PAGE)) for size in sorted({*LOGO_SIZES, *ICON_SIZES})}
            social = capture(page, social_page(svg), SOCIAL[0], SOCIAL[1], SOCIAL)
            lines = page.evaluate("[...document.querySelectorAll('h1,#tag,#foot')].map((e) => { const r = e.getBoundingClientRect(); "
                                  "return [r.height / parseFloat(getComputedStyle(e).fontSize), r.right]; })")
            if any(height > 1.8 or right > SOCIAL[0] - 40 for height, right in lines):
                raise LogoError("a text on the social preview wraps or runs out of the picture (name, tagline, footer: " + ", ".join(f"{h:.1f} lines high, right edge {r:.0f}" for h, r in lines) + ")")
    except cdp.CdpError as e:
        raise LogoError(f"Edge could not draw the pictures ({e}). Nothing was made.") from None
    if keep_raw is not None:
        keep_raw.mkdir(parents=True, exist_ok=True)
        for size, data in drawn.items():
            (keep_raw / f"raw_{size}.png").write_bytes(data)
        (keep_raw / "raw_social.png").write_bytes(social)
    return {s: drawn[s] for s in LOGO_SIZES}, {s: drawn[s] for s in ICON_SIZES}, social


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Make the PNG, ICO and social-preview pictures from assets/logo.svg with headless Edge.")
    ap.add_argument("--svg", type=Path, default=ROOT / "assets" / "logo.svg", help="the logo (default: assets/logo.svg)")
    ap.add_argument("--out", type=Path, default=ROOT / "assets" / "build", help="the folder for the pictures (default: assets/build, which git ignores)")
    ap.add_argument("--edge", default=None, help="the path of msedge.exe (default: the usual places)")
    ap.add_argument("--lock-dir", default=None, metavar="FOLDER", help="a folder that is the lock while Edge runs (see above)")
    ap.add_argument("--keep-raw", type=Path, default=None, metavar="FOLDER", help="also save the pictures as Edge drew them into this folder (to look at when a check fails)")
    ap.add_argument("--min-free-gb", type=float, default=3.0, help="stop before Edge starts when less memory than this is free (default 3; 0 = no check)")
    args = ap.parse_args(argv)
    try:
        svg = args.svg.read_text(encoding="utf-8")
        logo_markup(svg)
        if args.min_free_gb > 0:
            free = free_memory_gb()
            if free is not None and free < args.min_free_gb:
                raise LogoError(f"only {free:.1f} GB of memory are free (at least {args.min_free_gb:g} GB are wanted before a browser starts). Close programs and run again.")
        with edge_lock(args.lock_dir):
            logos, icons, social = render(svg, args.edge, args.keep_raw)
        ico = pack_ico(icons)
        problems = check_pictures(logos, ico, social)
        if problems:
            raise LogoError("The pictures are not as they should be, so none was written:\n  - " + "\n  - ".join(problems))
        args.out.mkdir(parents=True, exist_ok=True)
        files = {f"logo_{s}.png": logos[s] for s in LOGO_SIZES} | {"favicon.ico": ico, "social_preview.png": social}
        for name, data in files.items():
            (args.out / name).write_bytes(data)
    except OSError as e:
        print(f"The pictures were NOT made ({e.__class__.__name__}: {e.strerror or e}).", file=sys.stderr)
        return 1
    except LogoError as e:
        print(f"The pictures were NOT made. {e}", file=sys.stderr)
        return 1
    print(f"Made {len(files)} pictures in {args.out}:")
    for name, data in files.items():
        print(f"  {name:<20} {len(data):>8} bytes")
    print("They are binary files: git ignores the folder and the commit hook would refuse them. Look at them before you use them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
