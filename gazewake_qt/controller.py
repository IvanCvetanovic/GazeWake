"""One decoder, one clock, many views: the `Controller` is the only owner of the `QtPlayer` of a recording. Every view (the scene video in the main window, in a
floating dock, in a second window; the timeline; the playback bar) is a subscriber: it listens to the controller's signals and asks it to seek, step or play.

    ctl = Controller(rec)                                  # makes the player (one worker thread) from the recording
    ctl.frameShown.connect(view.set_frame)                 # (index, QImage, time_ms) in the GUI thread, the same picture object for every view
    ctl.positionChanged.connect(timeline.on_position)      # (playhead_ms, frame_index) at once when a seek or a step is asked (before the picture is there)
    ctl.seek_time(12_345.6); ctl.step(1); ctl.toggle_play()

The playhead is what the person asked for (a click on the timeline is at an exact millisecond); the picture shown is always the one of the frame table for that
time (`rec.frame_index_at`), delivered by the decoder a moment later. While playing, the playhead follows the delivered pictures.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .player_qt import QtPlayer
from .scale import TrackData, gaze_speed

__all__ = ["Controller", "INTERVAL_KEYS", "DEFAULT_VISIBLE_TRACKS", "SPEEDS", "TRAIL_MS"]

INTERVAL_KEYS = ("fixations", "saccades", "blinks")
SPEEDS = (0.25, 0.5, 1.0, 1.5, 2.0)
TRAIL_MS = 400.0
DEFAULT_VISIBLE_TRACKS = ("gaze_pupil_left_mm", "gaze_pupil_right_mm", "derived_gaze_speed")


class Controller(QObject):
    frameShown = Signal(int, QImage, float)           # a picture arrived: index, image, its time from the frame table
    positionChanged = Signal(float, int)              # playhead in ms, frame index of the playhead
    playingChanged = Signal(bool)
    speedChanged = Signal(float)
    visibleChanged = Signal()                         # the set of shown tracks and lanes changed
    overlayChanged = Signal()                         # gaze ring or trail switched
    errorOccurred = Signal(str)

    def __init__(self, rec, player: QtPlayer | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.rec = rec
        self.player = player if player is not None else QtPlayer.from_recording(rec, self)
        self.tracks = [TrackData.from_track(t) for t in rec.tracks] + [gaze_speed(rec.gaze)]       # the tracks of the export and one derived from the gaze table
        self.current: tuple[int, QImage, float] | None = None
        self.playhead_ms = 0.0
        self.target_index = 0
        self.playing = False
        self._intent_playing = False
        self.speed = 1.0
        self.show_gaze, self.show_trail = True, True
        ids = [t.id for t in self.tracks]
        chosen = [i for i in DEFAULT_VISIBLE_TRACKS if i in ids] or ids[:3]
        self.visible: set[str] = set(chosen[:3]) | set(INTERVAL_KEYS)
        self.player.frameReady.connect(self._on_frame)
        self.player.playingChanged.connect(self._on_playing)
        self.player.finished.connect(self._on_finished)
        self.player.errorOccurred.connect(self.errorOccurred)

    # ---- facts
    @property
    def duration_ms(self) -> float:
        """The end of the timeline and of the playhead: the recording's length (the last video frame may come a little before the last gaze or IMU sample)."""
        return max(float(self.rec.duration_ms), float(self.rec.frame_ms[-1]))

    @property
    def n_frames(self) -> int:
        return self.rec.n_frames

    @property
    def frame_index(self) -> int:
        """The picture that is on screen now (-1 before the first)."""
        return self.current[0] if self.current else -1

    def frame_time(self, index: int) -> float:
        return float(self.rec.frame_ms[index])

    # ---- asking for a place (applied at once to the playhead, the picture follows)
    def seek_time(self, ms: float) -> None:
        ms = max(0.0, min(float(ms), self.duration_ms))
        self.playhead_ms = ms
        self.target_index = self.rec.frame_index_at(ms)
        self.player.seekToTime(ms)
        self.positionChanged.emit(self.playhead_ms, self.target_index)

    def seek_frame(self, index: int) -> None:
        index = max(0, min(int(index), self.n_frames - 1))
        self.playhead_ms = self.frame_time(index)
        self.target_index = index
        self.player.seekToFrame(index)
        self.positionChanged.emit(self.playhead_ms, self.target_index)

    def step(self, n: int) -> None:
        """Pause and move `n` frames from the frame of the playhead (repeated steps add up even before the pictures are there)."""
        if self._intent_playing or self.playing:
            self.pause()
        self.seek_frame(self.target_index + n)

    def jump_ms(self, delta_ms: float) -> None:
        self.seek_time(self.playhead_ms + delta_ms)

    # ---- playing
    def toggle_play(self) -> None:
        if self._intent_playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        self._intent_playing = True
        self.player.play()

    def pause(self) -> None:
        self._intent_playing = False
        self.player.pause()

    def set_speed(self, speed: float) -> None:
        self.speed = float(speed)
        self.player.setSpeed(self.speed)
        self.speedChanged.emit(self.speed)

    # ---- what is shown
    def set_visible(self, key: str, on: bool) -> None:
        (self.visible.add if on else self.visible.discard)(key)
        self.visibleChanged.emit()

    def is_visible(self, key: str) -> bool:
        return key in self.visible

    def set_overlay(self, gaze: bool | None = None, trail: bool | None = None) -> None:
        if gaze is not None:
            self.show_gaze = bool(gaze)
        if trail is not None:
            self.show_trail = bool(trail)
        self.overlayChanged.emit()

    # ---- the player's answers (GUI thread)
    def _on_frame(self, index: int, image: QImage, ms: float) -> None:
        self.current = (index, image, ms)
        if self.playing and self._intent_playing:                 # while playing the playhead follows the pictures (not a late picture of a pause or a step)
            self.playhead_ms, self.target_index = ms, index
            self.positionChanged.emit(ms, index)
        self.frameShown.emit(index, image, ms)

    def _on_playing(self, playing: bool) -> None:
        self.playing = playing
        self._intent_playing = playing
        self.playingChanged.emit(playing)

    def _on_finished(self) -> None:
        self._intent_playing = False

    def close(self) -> None:
        self.player.close()
