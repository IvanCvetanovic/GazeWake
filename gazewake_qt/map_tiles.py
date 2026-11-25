"""The street map behind the route: OpenStreetMap tiles, OFF by default and loaded only after the person switches them on (the panel's "Street map" switch).

Nothing in the program touches the network unless that switch is on: `TileLoader` imports QtNetwork and makes its network manager only when the first tile is asked for.
What goes over the network: one request per map picture ("tile": 256 x 256 pixels) to tile.openstreetmap.org, whose address names the zoom level and the tile (so
OpenStreetMap learns which area is looked at, and the IP address of this PC, as with any web map). A request carries a User-Agent that names this program (the usage rules
of the tile server ask for one). Pictures are kept in a cache on this PC (QNetworkDiskCache in the cache folder of the program, at most DISK_CACHE_BYTES, and the headers of the
server decide how long a picture counts as fresh) and the newest MEMORY_TILES in memory, so panning back costs no request, and at most MAX_IN_FLIGHT requests run at the same time.
A tile that fails is asked again no sooner than RETRY_AFTER_S seconds later, and the failure is reported once, in one plain sentence, until a tile arrives again.

The map maths (tile numbers, corners, the zoom level for a view) is plain Python (no Qt) and is tested without a display. The route panel draws a tile between the pixel
positions of its two corners, through the panel's own projection (`route_geometry.Projection`), so the tiles and the route are placed by the same rule.
"""
from __future__ import annotations

import os
import time
from collections import OrderedDict

from PySide6.QtCore import QObject, Signal

from .tile_math import (ATTRIBUTION, COPYRIGHT_URL, MAX_ZOOM, MIN_ZOOM, PRIVACY_TEXT, PROBLEM_TEXT, TILE_PX, TILE_URL, USER_AGENT, tile_url, tile_at, tile_nw, visible_tiles, zoom_for)  # noqa: F401

__all__ = ["TileLoader", "default_cache_dir", "MAX_IN_FLIGHT", "MEMORY_TILES", "RETRY_AFTER_S", "DISK_CACHE_BYTES"]

MAX_IN_FLIGHT = 4
MEMORY_TILES = 192
RETRY_AFTER_S = 30.0
DISK_CACHE_BYTES = 150 * 1024 * 1024


def default_cache_dir() -> str:
    """The folder of the tile cache: the program's cache folder (outside the program and the recordings), '' when the system gives none."""
    try:
        from PySide6.QtCore import QStandardPaths
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    except Exception:  # noqa: BLE001 - no cache is not a reason to refuse the map
        return ""
    return os.path.join(base, "osm_tiles") if base else ""


# ---------------------------------------------------------------------------------------------------------------------------------------------------- the loader
class TileLoader(QObject):
    """Asks for tiles, keeps them, and says when one has come. `image(z, x, y)` is the picture if it is here (else None); `want(keys)` starts what is missing (at most
    MAX_IN_FLIGHT at a time; the rest is asked for again at the next paint, which every arriving tile causes).

    `fetch` (for tests): a function `fetch(key, url)` that takes the place of the network and later calls `deliver(key, data_or_None)`; `clock` (for tests) replaces time.monotonic."""

    tileReady = Signal()                  # a tile has arrived: the map is drawn again
    problem = Signal(str)                # the one plain sentence about a failure ("" when tiles come again)

    def __init__(self, parent=None, *, fetch=None, cache_dir: str | None = None, clock=time.monotonic):
        super().__init__(parent)
        self._fetch = fetch
        self._cache_dir = default_cache_dir() if cache_dir is None else cache_dir
        self._clock = clock
        self._mem: OrderedDict = OrderedDict()
        self._pending: set = set()
        self._failed: dict = {}
        self._replies: dict = {}
        self._nam = None
        self._reported = False
        self.requests = 0                              # tiles asked for (the network or the stand-in), for the tests
        self.closed = False

    # ---- what is held
    def image(self, z: int, x: int, y: int):
        key = (z, x, y)
        img = self._mem.get(key)
        if img is not None:
            self._mem.move_to_end(key)
        return img

    def in_flight(self) -> int:
        return len(self._pending)

    # ---- asking
    def want(self, keys) -> int:
        """Start the tiles of `keys` that are neither here, nor on their way, nor failed a moment ago; returns how many were started."""
        if self.closed:
            return 0
        started = 0
        now = self._clock()
        for key in keys:
            if len(self._pending) >= MAX_IN_FLIGHT:
                break
            if key in self._mem or key in self._pending:
                continue
            if now - self._failed.get(key, -1e9) < RETRY_AFTER_S:
                continue
            self._pending.add(key)
            self.requests += 1
            started += 1
            self._start(key)
        return started

    def _start(self, key) -> None:
        url = tile_url(*key)
        if self._fetch is not None:
            self._fetch(key, url)
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtNetwork import QNetworkRequest
        nam = self._manager()
        req = QNetworkRequest(QUrl(url))
        req.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, USER_AGENT)
        req.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute, QNetworkRequest.CacheLoadControl.PreferCache)
        req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        req.setTransferTimeout(15000)
        reply = nam.get(req)
        self._replies[key] = reply
        reply.finished.connect(lambda k=key, r=reply: self._reply_done(k, r))

    def _manager(self):
        if self._nam is None:
            from PySide6.QtCore import QCoreApplication, QDir
            from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache
            self._nam = QNetworkAccessManager(self)
            if self._cache_dir:
                try:
                    os.makedirs(self._cache_dir, exist_ok=True)
                    cache = QNetworkDiskCache(self._nam)
                    cache.setCacheDirectory(QDir.toNativeSeparators(self._cache_dir))
                    cache.setMaximumCacheSize(DISK_CACHE_BYTES)
                    self._nam.setCache(cache)
                except OSError:
                    pass                                                       # no cache folder: the tiles are asked for each time
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self.close)                            # no request is left running when the program ends
        return self._nam

    def _reply_done(self, key, reply) -> None:
        from PySide6.QtNetwork import QNetworkReply
        self._replies.pop(key, None)
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        data = bytes(reply.readAll()) if ok else None
        reply.deleteLater()
        self.deliver(key, data)

    # ---- the answer (the network's, or a test's)
    def deliver(self, key, data) -> None:
        self._pending.discard(key)
        if self.closed:
            return
        from PySide6.QtGui import QImage
        image = QImage.fromData(data) if data else QImage()
        if image.isNull():
            self._failed[key] = self._clock()
            if not self._reported:
                self._reported = True
                self.problem.emit(PROBLEM_TEXT)
            return
        self._failed.pop(key, None)
        self._mem[key] = image
        while len(self._mem) > MEMORY_TILES:
            self._mem.popitem(last=False)
        if self._reported:
            self._reported = False
            self.problem.emit("")                                              # tiles come again: the sentence goes away
        self.tileReady.emit()

    def close(self) -> None:
        """Stop every request that is running; the loader asks for nothing more."""
        self.closed = True
        for key, reply in list(self._replies.items()):
            try:
                reply.abort()
                reply.deleteLater()
            except RuntimeError:
                pass
        self._replies.clear()
        self._pending.clear()

