"""The map maths of the street map behind the route (no Qt, no network): tile numbers, corners, the zoom level for a view, the tiles that cover a box.

Web Mercator, the way OpenStreetMap numbers its tiles: at zoom z the world is 2**z by 2**z tiles of 256 x 256 pixels, column 0 / row 0 in the north-west.
"""
from __future__ import annotations

import math

__all__ = ["TILE_URL", "COPYRIGHT_URL", "ATTRIBUTION", "USER_AGENT", "TILE_PX", "MIN_ZOOM", "MAX_ZOOM", "MAX_VISIBLE_TILES", "PRIVACY_TEXT", "PROBLEM_TEXT", "tile_url", "tile_at", "tile_nw", "zoom_for", "visible_tiles"]

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
COPYRIGHT_URL = "https://www.openstreetmap.org/copyright"
ATTRIBUTION = "\u00a9 OpenStreetMap contributors"
USER_AGENT = "GazeWake-desktop-viewer/1.0 (local research tool; shows OpenStreetMap tiles on request)"
TILE_PX = 256
MIN_ZOOM, MAX_ZOOM = 0, 19
EQUATOR_M_PER_PX_AT_Z0 = 156543.03392804097        # metres per pixel of a 256 pixel world tile at the equator
MAX_VISIBLE_TILES = 60                              # never ask for more than this many tiles for one view (a huge panel at a high zoom)
PRIVACY_TEXT = ("Street map: the map pictures come from openstreetmap.org (internet needed); it learns which area you look at, not your recording.")
PROBLEM_TEXT = "The street map could not be loaded. Check the internet connection, or switch the street map off to see the plain route."


# ---------------------------------------------------------------------------------------------------------------------------------------------------- the map maths
def tile_url(z: int, x: int, y: int) -> str:
    return TILE_URL.format(z=z, x=x, y=y)


def tile_at(lat: float, lon: float, z: int) -> tuple[float, float]:
    """The (fractional) tile column and row of a place at zoom `z` (Web Mercator, as OpenStreetMap numbers its tiles; row 0 is in the north)."""
    n = 2.0 ** z
    lat = max(min(lat, 85.05112878), -85.05112878)
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x, min(max(y, 0.0), n)                      # (the clip latitude is rounded: the row must not leave the map by a rounding error)


def tile_nw(x: float, y: float, z: int) -> tuple[float, float]:
    """(lat, lon) of the north-west corner of tile (x, y) at zoom `z` (fractions allowed: the inverse of `tile_at`)."""
    n = 2.0 ** z
    return math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / n)))), x / n * 360.0 - 180.0


def zoom_for(scale_px_per_m: float, lat: float) -> int:
    """The zoom level whose tiles come out about one tile pixel per screen pixel at `lat` for a view of `scale_px_per_m` pixels per metre."""
    if not (scale_px_per_m > 0.0) or not math.isfinite(scale_px_per_m):
        return MIN_ZOOM
    cos = max(math.cos(math.radians(max(min(lat, 85.0), -85.0))), 1e-3)
    z = math.log2(EQUATOR_M_PER_PX_AT_Z0 * cos * scale_px_per_m)
    return int(min(max(round(z), MIN_ZOOM), MAX_ZOOM))


def visible_tiles(lat_s: float, lat_n: float, lon_w: float, lon_e: float, z: int, limit: int = MAX_VISIBLE_TILES) -> list[tuple[int, int, int]]:
    """(z, x, y) of the tiles that cover the box, nearest the middle first; [] when more than `limit` would be needed. Columns wrap round the world; rows are clipped."""
    n = 2 ** z
    x0, y0 = tile_at(lat_n, lon_w, z)
    x1, y1 = tile_at(lat_s, lon_e, z)
    cols = range(math.floor(x0), math.floor(x1) + 1)
    rows = range(max(math.floor(y0), 0), min(math.floor(y1), n - 1) + 1)
    if len(cols) * len(rows) > limit or len(cols) * len(rows) == 0:
        return []
    mid_x, mid_y = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    keys = [(z, c % n, r) for c in cols for r in rows]
    return sorted(set(keys), key=lambda k: (k[1] + 0.5 - mid_x % n) ** 2 + (k[2] + 0.5 - mid_y) ** 2)
