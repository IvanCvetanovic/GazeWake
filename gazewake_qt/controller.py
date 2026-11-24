"""One decoder, one clock, many views: the `Controller` is the only owner of the video player of a recording. Every view (the scene video in the main window, in a
floating dock, in a second window; the timeline; the playback bar) is a subscriber: it listens to the controller's signals and asks it to seek, step or play.

    ctl = Controller(rec)                                  # makes the player from the recording (player_factory: "auto", or kind="pyav" / "qtmm")
    ctl.frameShown.connect(view.set_frame)                 # (index, QImage, time_ms) in the GUI thread, the same picture object for every view
    ctl.positionChanged.connect(timeline.on_position)      # (playhead_ms, frame_index) at once when a seek or a step is asked (before the picture is there)
    ctl.seek_time(12_345.6); ctl.step(1); ctl.toggle_play()

The playhead is what the person asked for (a click on the timeline is at an exact millisecond); the picture shown is always the one of the frame table for that
time (`rec.frame_index_at`), delivered by the decoder a moment later. While playing, the playhead follows the delivered pictures, except for pictures that were asked
for before the last seek (they are still on their way when the seek is made): those are dropped, so that the playhead never steps back (or jumps ahead) because of them.

The controller knows the player only by its surface (signals frameReady, playingChanged, finished, errorOccurred; methods seekToFrame, seekToTime, play, pause, setSpeed,
close). What only one of the players has is used when it is there and left out when it is not (no isinstance): `settled`, a signal for a picture that cannot be shown
(`player_factory.UNAVAILABLE_SIGNAL_NAMES`) and warnings (a `warning` signal with a text, or a `warning` text, and a `warnings` list).
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from .player_factory import UNAVAILABLE_SIGNAL_NAMES, make_player, optional_signal, player_warning
from .scale import TrackData, gaze_speed

__all__ = ["Controller", "INTERVAL_KEYS", "DEFAULT_VISIBLE_TRACKS", "SPEEDS", "TRAIL_MS", "STALE_GIVE_UP_MS"]

INTERVAL_KEYS = ("fixations", "saccades", "blinks")
SPEEDS = (0.25, 0.5, 1.0, 1.5, 2.0)
TRAIL_MS = 400.0
DEFAULT_VISIBLE_TRACKS = ("gaze_pupil_left_mm", "gaze_pupil_right_mm", "derived_gaze_speed", "emp_hr_bpm", "emp_skin_temp_c")      # the last two (wristband heart rate and skin temperature) only when the Urban Heat database is there
STALE_GIVE_UP_MS = 3000                                     # a seek that is not answered by its own picture for this long (and gave no error) stops holding pictures back


class Controller(QObject):
    frameShown = Signal(int, QImage, float)           # a picture arrived: index, image, its time from the frame table
    positionChanged = Signal(float, int)              # playhead in ms, frame index of the playhead
    playingChanged = Signal(bool)
    speedChanged = Signal(float)
    visibleChanged = Signal()                         # the set of shown tracks and lanes changed
    tracksChanged = Signal()                          # a signal track came, was replaced by a newer one (same id) or went (`set_track`, `remove_track`): the lists and the timeline read `tracks` again
    overlayChanged = Signal()                         # gaze ring or trail switched
    errorOccurred = Signal(str)
    settled = Signal(int)                             # the player (if it says so) answered every request; the argument is the index shown
    pictureUnavailable = Signal(int, str)             # the player (if it says so) cannot show this picture: index, plain reason
    warningRaised = Signal(str)                       # the player (if it says so) has something about this video that the person should know (a plain sentence)

    def __init__(self, rec, player=None, parent: QObject | None = None, *, tracks=None, kind: str = "auto"):
        """`player`: an object with the player surface (a test double, say); without one the factory makes the player `kind` ("auto": Qt Multimedia, else
        PyAV, see player_factory.auto_order). `tracks`: the signal tracks as `scale.TrackData` list when the loader has built them (with their pyramids) on its worker thread; without them they are built here."""
        super().__init__(parent)
        self.rec = rec
        self.player = player if player is not None else make_player(kind, rec, self)
        self.tracks = list(tracks) if tracks is not None else [TrackData.from_track(t) for t in rec.tracks] + [gaze_speed(rec.gaze)]
        self.current: tuple[int, QImage, float] | None = None
        self.playhead_ms = 0.0
        self.target_index = 0
        self.playing = False
        self._intent_playing = False
        self._pending: list[int] = []                 # the pictures that were asked for by a seek or a step and have not come yet, oldest first
        self.tracks_version = 0                       # counts the changes of `tracks` made by `set_track` and `remove_track` (a picture that depends on the tracks is drawn again when it moves)
        self.stale_dropped = 0                        # pictures dropped because they were asked for before a seek
        self.warnings: list[str] = []                 # what the player has said about this video, each sentence once
        self._give_up = QTimer(self)
        self._give_up.setSingleShot(True)
        self._give_up.timeout.connect(self._clear_pending)
        self.speed = 1.0
        self.show_gaze, self.show_trail = True, True
        ids = [t.id for t in self.tracks]
        chosen = [i for i in DEFAULT_VISIBLE_TRACKS if i in ids] or ids[:3]
        self.visible: set[str] = set(chosen[:len(DEFAULT_VISIBLE_TRACKS)]) | set(INTERVAL_KEYS)
        self.player.frameReady.connect(self._on_frame)
        self.player.playingChanged.connect(self._on_playing)
        self.player.finished.connect(self._on_finished)
        self.player.errorOccurred.connect(self._on_error)
        sig = optional_signal(self.player, "settled")
        if sig is not None:
            sig.connect(self.settled)
        sig = optional_signal(self.player, *UNAVAILABLE_SIGNAL_NAMES)
        if sig is not None:
            sig.connect(self._on_unavailable)
        sig = optional_signal(self.player, "warning")
        if sig is not None:                                                  # a signal with the text: sentences come now (found at open) or later
            sig.connect(self._on_warning)
        said = getattr(self.player, "warnings", None)
        if isinstance(said, (list, tuple)):
            self.warnings.extend(str(w) for w in said if str(w) not in self.warnings)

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

    @property
    def warning(self) -> str:
        """What the player says about this video that the person should know (plain words; the sentences so far, one after another), "" when it has nothing to say."""
        text = player_warning(self.player)                                      # a player whose `warning` is a plain text
        return " ".join(([text] if text and text not in self.warnings else []) + self.warnings)

    def frame_time(self, index: int) -> float:
        return float(self.rec.frame_ms[index])

    # ---- asking for a place (applied at once to the playhead, the picture follows)
    def _expect(self, index: int) -> None:
        self._pending.append(index)
        self._give_up.start(STALE_GIVE_UP_MS)

    def _clear_pending(self) -> None:
        self._pending.clear()
        self._give_up.stop()

    def seek_time(self, ms: float) -> None:
        ms = max(0.0, min(float(ms), self.duration_ms))
        self.playhead_ms = ms
        self.target_index = self.rec.frame_index_at(ms)
        self._expect(self.target_index)
        self.player.seekToTime(ms)
        self.positionChanged.emit(self.playhead_ms, self.target_index)

    def seek_frame(self, index: int) -> None:
        index = max(0, min(int(index), self.n_frames - 1))
        self.playhead_ms = self.frame_time(index)
        self.target_index = index
        self._expect(index)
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

    # ---- tracks that come after the window is up (the phone speed of a GPS route that is read or shifted at run time)
    def set_track(self, td: TrackData) -> None:
        """Add the signal `td` (a `scale.TrackData` with its pyramid built), or replace the one with the same id in its place; whether it is shown stays as it was (a new
        one is not shown until it is ticked). The signals list and the timeline follow through `tracksChanged`."""
        at = next((i for i, t in enumerate(self.tracks) if t.id == td.id), None)
        if at is None:
            self.tracks.append(td)
        else:
            self.tracks[at] = td
        self.tracks_version += 1
        self.tracksChanged.emit()

    def remove_track(self, track_id: str) -> bool:
        """Take the signal with this id away (it is no longer shown either). False when there was none."""
        at = next((i for i, t in enumerate(self.tracks) if t.id == track_id), None)
        if at is None:
            return False
        del self.tracks[at]
        self.visible.discard(track_id)
        self.tracks_version += 1
        self.tracksChanged.emit()
        self.visibleChanged.emit()
        return True

    def set_overlay(self, gaze: bool | None = None, trail: bool | None = None) -> None:
        if gaze is not None:
            self.show_gaze = bool(gaze)
        if trail is not None:
            self.show_trail = bool(trail)
        self.overlayChanged.emit()

    # ---- the player's answers (GUI thread)
    def _on_frame(self, index: int, image: QImage, ms: float) -> None:
        if self._pending:
            if index in self._pending:                                 # the answer to a seek (to the newest one, or to an older one that live scrubbing passed)
                last = len(self._pending) - 1 - self._pending[::-1].index(index)
                del self._pending[:last + 1]
                if not self._pending:
                    self._give_up.stop()
            elif self.playing or self._intent_playing:                 # a picture of the old play position, asked for before the seek: it must not show or move the playhead
                self.stale_dropped += 1
                return
        self.current = (index, image, ms)
        if self.playing and self._intent_playing and not self._pending:   # while playing the playhead follows the pictures (not a late picture of a pause or a step)
            self.playhead_ms, self.target_index = ms, index
            self.positionChanged.emit(ms, index)
        self.frameShown.emit(index, image, ms)

    def _on_playing(self, playing: bool) -> None:
        self.playing = playing
        self._intent_playing = playing
        self.playingChanged.emit(playing)

    def _on_finished(self) -> None:
        self._intent_playing = False

    def _on_error(self, message: str) -> None:
        self._clear_pending()                                          # the answer that was waited for will not come: pictures count again
        self.errorOccurred.emit(message)

    def _on_warning(self, text: str) -> None:
        if text and text not in self.warnings:
            self.warnings.append(str(text))
            self.warningRaised.emit(str(text))

    def _on_unavailable(self, index: int, reason: str = "") -> None:
        if index in self._pending:
            self._pending.remove(index)
        if not reason:                                                       # (the player's signal carries only the number: its own reason, if it has one, goes to the view)
            ask = getattr(self.player, "unavailable_reason", None)
            try:
                reason = ask(int(index)) or "" if callable(ask) else ""
            except (TypeError, RuntimeError):                                # (a player that is being deleted, or one whose method takes something else)
                reason = ""
            reason = str(reason).strip()
            if reason:
                reason = reason[0].upper() + reason[1:] + ("" if reason[-1] in ".!?" else ".")
        self.pictureUnavailable.emit(int(index), str(reason))

    def close(self) -> None:
        self._give_up.stop()
        self.player.close()
