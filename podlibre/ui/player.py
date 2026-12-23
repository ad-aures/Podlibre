"""The player in the drawer at the foot of the window.

Where an episode plays. It is in the drawer with Tasks, Errors and the Log
because playing is something you do *while* you are somewhere else -- reading
the transcript, filling in the metadata -- and a player on a page of its own
would take the work away to listen to it.

An episode is a list of clips and :class:`QMediaPlayer` plays one file, so
the clips are held as a queue and the next one starts when one ends. That is
the order the exporter writes them in. Honouring each clip's start as real
silence is a mix rather than a queue, and belongs with the editor.

One bar for the whole episode: the lengths are already in the show file, so
the position is this clip's position plus the ones before it and nothing has
to be decoded to draw the bar.
"""
from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QSlider, QVBoxLayout, QWidget)

from . import icons
from ..i18n import t

#: How far the two skip buttons jump, in milliseconds. Thirty seconds is what
#: every podcast player uses, which is the reason to use it: it is the one
#: number a listener already knows without reading the button.
SKIP_MS = 30_000

#: The speeds offered. Not a free number: a spin box asks the listener to
#: have an opinion about 1.3, and these three are the ones people use.
SPEEDS = (1.0, 1.5, 2.0)

#: How large the artwork is drawn beside the controls.
#: The biggest the artwork is drawn, and the size it is handed over at.
#: The drawer is three hundred pixels tall and the cover takes the height
#: of it, so the picture of what is playing is the picture of what is
#: playing rather than a bullet point beside its name.
COVER = 280

#: And the smallest, for a drawer somebody has made short.
LEAST_COVER = 56


def spoken(ms: int) -> str:
    """``m:ss``, or ``h:mm:ss`` once there is an hour of it.

    Not a duration field: this counts up while something plays, and
    ``0:07:03`` for seven minutes reads as a stopwatch nobody started.
    """
    if ms < 0:
        ms = 0
    seconds = ms // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


#: The states in which a file has been named and cannot yet be sought, and
#: the ones in which it can.
STILL_OPENING = (QMediaPlayer.MediaStatus.LoadingMedia,)
READY = (QMediaPlayer.MediaStatus.LoadedMedia,
         QMediaPlayer.MediaStatus.BufferedMedia)


def locate(lengths, ms: int) -> tuple[int, int]:
    """``(which clip, how far into it)`` for a point in the whole episode.

    Past the end lands at the end of the last clip rather than nowhere: a
    slider dragged to the far right is a request to be at the end, and the
    arithmetic that rounds the wrong way there leaves it playing for ever.
    """
    if not lengths:
        return 0, 0
    ms = max(0, ms)
    for index, length in enumerate(lengths):
        if ms < length or index == len(lengths) - 1:
            return index, min(ms, length)
        ms -= length
    return len(lengths) - 1, lengths[-1]


class _Cover(QLabel):
    """The artwork: a square as tall as the drawer, and the first thing to
    go when the window is narrow.

    A label with a picture in it reports that picture as the smallest it
    can be, so a square this size became a width the window could not be
    dragged below -- and a height the drawer could not be shortened past.
    This one asks for its square and gives it up, which is what the size
    policy beside it is for: shrink either way, grow neither.
    """

    def __init__(self, side: int):
        super().__init__()
        self.side = side

    def sizeHint(self) -> QSize:
        return QSize(self.side, self.side)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)


class Player(QWidget):
    """Cover, title, transport, position, volume and speed, in one row."""

    #: Anything worth putting in the status line -- a file that will not play.
    said = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # No styled background: it sits inside the drawer, which paints its
        # own, and a styled widget with no ground named paints the desktop's.
        self.setObjectName("PlayerPanel")

        #: ``[(path, length in ms), …]`` and where in them we are.
        self._clips: list = []
        self._at = 0
        #: Where in the clip to go once it has opened, or None: a place
        #: asked for while the file could not yet be sought.
        self._wanted = None
        #: True while the slider is being dragged, so the player's own
        #: position does not fight the hand holding it.
        self._dragging = False

        self.player = QMediaPlayer(self)
        # Kept as an attribute, not a local: an audio output that nothing
        # holds is collected, and the player goes silent with no error.
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(self._moved)
        self.player.durationChanged.connect(self._measured)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.mediaStatusChanged.connect(self._status_changed)
        self.player.errorOccurred.connect(self._went_wrong)

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(12)

        self.cover = _Cover(LEAST_COVER)
        self.cover.setObjectName("PlayerCover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setSizePolicy(QSizePolicy.Policy.Preferred,
                                 QSizePolicy.Policy.Maximum)
        #: The artwork as it was handed over, which is the size it is drawn
        #: at when the drawer is at its tallest. Kept, because the label is
        #: resized with the drawer and a scaled copy cannot be scaled back.
        self._art = None
        row.addWidget(self.cover)

        column = QVBoxLayout()
        column.setSpacing(6)
        # The name and the controls as one block in the middle, rather than
        # one at the top of the drawer and the other at the foot of it with
        # two hundred pixels of nothing between them.
        column.addStretch(1)
        self.title = QLabel()
        self.title.setObjectName("PlayerTitle")
        # Ignored, not Preferred: a label demands room for all of its text,
        # and an episode called something long would widen the whole window
        # rather than being cut off in a drawer that is already as wide as
        # the window is.
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored,
                                 QSizePolicy.Policy.Preferred)
        column.addWidget(self.title)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.play_button = self._button("play", self.toggle)
        self.back_button = self._button("rewind", lambda: self.skip(-SKIP_MS),
                                        text=str(SKIP_MS // 1000))
        self.on_button = self._button("advance", lambda: self.skip(SKIP_MS),
                                      text=str(SKIP_MS // 1000))
        controls.addWidget(self.back_button)
        controls.addWidget(self.play_button)
        controls.addWidget(self.on_button)

        self.elapsed = QLabel(spoken(0))
        self.elapsed.setObjectName("PlayerTime")
        controls.addWidget(self.elapsed)

        self.scrub = QSlider(Qt.Orientation.Horizontal)
        self.scrub.setObjectName("PlayerScrub")
        self.scrub.setRange(0, 0)
        self.scrub.sliderPressed.connect(self._grabbed)
        self.scrub.sliderReleased.connect(self._let_go)
        self.scrub.setSizePolicy(QSizePolicy.Policy.Expanding,
                                 QSizePolicy.Policy.Fixed)
        controls.addWidget(self.scrub, 1)

        self.total = QLabel(spoken(0))
        self.total.setObjectName("PlayerTime")
        controls.addWidget(self.total)

        # A list rather than three buttons: three more buttons in this row
        # pushed the position bar out of a window at its smallest, and a
        # speed is one choice out of three, which is what a list is.
        self.speed = QComboBox()
        self.speed.setObjectName("PlayerSpeed")
        for one in SPEEDS:
            self.speed.addItem(f"×{one:g}", one)
        self.speed.currentIndexChanged.connect(
            lambda index: self.set_speed(self.speed.itemData(index)))
        controls.addWidget(self.speed)

        self.volume_mark = QLabel()
        self.volume_mark.setObjectName("PlayerMark")
        icons.apply(self.volume_mark, "volume", "text_dim")
        controls.addWidget(self.volume_mark)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setObjectName("PlayerVolume")
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(60)
        self.volume.valueChanged.connect(self._volume_moved)
        self._volume_moved(self.volume.value())
        controls.addWidget(self.volume)

        column.addLayout(controls)
        column.addStretch(1)
        row.addLayout(column, 1)
        self._enable(False)
        # Every word on this row is said here, at the start as at a change
        # of language, so none of them is named in two places.
        self.retranslate()

    def resizeEvent(self, event):
        """The cover is as tall as the drawer, whatever height that is."""
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        """Square, the height of the row, with the artwork scaled into it."""
        room = self.height() - 20                   # the row's own margins
        side = max(LEAST_COVER, min(COVER, room))
        if side == self.cover.side:
            return
        self.cover.side = side
        self.cover.updateGeometry()
        self._draw_cover()

    def _draw_cover(self) -> None:
        """What the label shows: the artwork at the size it is drawn now.

        Scaled down from the one handed over rather than up from a small
        one: a 56-pixel picture stretched across a tall drawer is worse
        than the empty square the theme draws.
        """
        if self._art is None or self._art.isNull():
            self.cover.clear()
            return
        ratio = self._art.devicePixelRatio() or 1.0
        if round(self._art.width() / ratio) == self.cover.side:
            self.cover.setPixmap(self._art)
            return
        self.cover.setPixmap(self._art.scaled(
            round(self.cover.side * ratio), round(self.cover.side * ratio),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def _button(self, mark: str, clicked, text: str = "") -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("PlayerButton")
        button.setProperty("variant", "flat")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if mark:
            icons.apply(button, mark, "text")
        if clicked is not None:
            button.clicked.connect(lambda _checked=False: clicked())
        return button

    # ---- what to play ----------------------------------------------------
    def set_episode(self, title: str, clips, cover=None) -> None:
        """Hand it an episode: its name, its clips in order, its artwork.

        *clips* is ``[(absolute path, length in ms), …]``. Stops whatever was
        playing: the drawer shows one episode, and the one the window is on
        is the one it shows. The same clips again are left playing, since
        the window hands the episode over at every redraw.
        """
        clips = [(path, max(0, int(length or 0))) for path, length in clips]
        self.title.setText(title or t("player.nothing"))
        # The whole of it where the label had to cut it short.
        self.title.setToolTip(title)
        self._art = cover
        self._draw_cover()
        if clips and clips == self._clips:
            return
        self.player.stop()
        self._clips = clips
        self._at = 0
        self._wanted = None
        self.scrub.setRange(0, self.length())
        self.total.setText(spoken(self.length()))
        self.elapsed.setText(spoken(0))
        self._enable(bool(self._clips))
        if self._clips:
            self._load(0)

    def clear(self) -> None:
        """Nothing is open. Said rather than left showing the last episode."""
        self.set_episode("", [])

    def length(self) -> int:
        """The whole episode, in milliseconds."""
        return sum(length for _path, length in self._clips)

    # ---- the transport ---------------------------------------------------
    def toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif self._clips:
            self.player.play()

    def play(self) -> bool:
        """Start, or carry on if it is already going.

        What something outside the drawer asks for -- a page with a Play
        button on it. Not `toggle`, which would stop what it meant to
        start if the drawer was already playing it.
        """
        if not self._clips:
            return False
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.player.play()
        return True

    def pause(self) -> None:
        """Stop where it is, to be carried on from there.

        What a page that started something asks for when it is done with
        it. Nothing happens when nothing is playing, which is why it is not
        `toggle`: that would start what this meant to stop.
        """
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()

    def where(self):
        """``(the files, how far in, whether it is moving)``, or None.

        The files in the order they play, as their paths; the position
        across all of them, in milliseconds. None when nothing is loaded:
        a position in nothing is not zero.

        For a page that draws something *about* what is playing -- a meter,
        a cursor -- and has to know where the sound is without being the
        thing that makes it.
        """
        if not self._clips:
            return None
        playing = (self.player.playbackState()
                   == QMediaPlayer.PlaybackState.PlayingState)
        return (tuple(path for path, _length in self._clips),
                self.position(), playing)

    def skip(self, by_ms: int) -> None:
        self.seek(self.position() + by_ms)

    def seek(self, ms: int) -> None:
        """Go to a point in the whole episode, across clips."""
        if not self._clips:
            return
        lengths = [length for _path, length in self._clips]
        index, within = locate(lengths, min(max(0, ms), self.length()))
        if index != self._at:
            was_playing = (self.player.playbackState()
                           == QMediaPlayer.PlaybackState.PlayingState)
            self._load(index)
            if was_playing:
                self.player.play()
        if self.player.mediaStatus() in STILL_OPENING:
            # A file that is still being opened cannot be sought, and the
            # player does not remember being asked: it started the clip
            # from its beginning. Kept, and done when the file is ready.
            self._wanted = within
        else:
            self._wanted = None
            self.player.setPosition(within)
        self._draw(self.before() + within)

    def set_speed(self, speed: float) -> None:
        self.player.setPlaybackRate(speed)
        if self.speed.currentData() != speed:
            self.speed.setCurrentIndex(self.speed.findData(speed))

    def position(self) -> int:
        """Where we are in the whole episode, in milliseconds.

        Where it is about to be, while a file it was asked to seek into is
        still opening: the player says zero until then, and anything drawn
        from that would jump to the start of the clip and back.
        """
        if self._wanted is not None:
            return self.before() + self._wanted
        return self.before() + self.player.position()

    def before(self) -> int:
        """The length of the clips ahead of the one playing."""
        return sum(length for _path, length in self._clips[:self._at])

    # ---- the plumbing ----------------------------------------------------
    def _load(self, index: int) -> None:
        self._at = index
        self._wanted = None
        path, _length = self._clips[index]
        self.player.setSource(QUrl.fromLocalFile(path))

    def _enable(self, on: bool) -> None:
        for widget in (self.play_button, self.back_button, self.on_button,
                       self.scrub, self.speed):
            widget.setEnabled(on)

    def _grabbed(self) -> None:
        self._dragging = True

    def _let_go(self) -> None:
        self._dragging = False
        self.seek(self.scrub.value())

    def _moved(self, position: int) -> None:
        if not self._dragging:
            self._draw(self.before() + position)

    def _measured(self, duration: int) -> None:
        """What the file turns out to be, which the show file only guessed.

        A clip's length is written when it is imported and can be wrong -- an
        edited file, a show folder copied about. The decoder knows, so its
        answer replaces the guess and the bar stops lying.
        """
        if duration <= 0 or not self._clips:
            return
        path, length = self._clips[self._at]
        if abs(duration - length) < 1000:
            return
        self._clips[self._at] = (path, duration)
        self.scrub.setRange(0, self.length())
        self.total.setText(spoken(self.length()))

    def _draw(self, position: int) -> None:
        self.elapsed.setText(spoken(position))
        if not self._dragging:
            was = self.scrub.blockSignals(True)
            self.scrub.setValue(position)
            self.scrub.blockSignals(was)

    def _state_changed(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        icons.apply(self.play_button, "pause" if playing else "play", "text")
        self.play_button.setToolTip(t("player.pause" if playing
                                      else "player.play"))

    def _status_changed(self, status) -> None:
        """One clip ended: start the next, or stop at the end of the last.

        And one clip opened: go to the place that was asked for while it
        was still opening.
        """
        if status in READY and self._wanted is not None:
            wanted, self._wanted = self._wanted, None
            self.player.setPosition(wanted)
        if status != QMediaPlayer.MediaStatus.EndOfMedia:
            return
        if self._at + 1 < len(self._clips):
            self._load(self._at + 1)
            self.player.play()
        else:
            self._draw(self.length())

    def _volume_moved(self, value: int) -> None:
        # A slider is linear and hearing is not: half way up a linear slider
        # is nearly as loud as the top. Qt's own conversion is what every
        # other volume control on the desktop uses.
        self.output.setVolume(QAudio.convertVolume(
            value / 100.0, QAudio.VolumeScale.LogarithmicVolumeScale,
            QAudio.VolumeScale.LinearVolumeScale))

    def _went_wrong(self, _error, message: str) -> None:
        """Said, not swallowed: a file that will not play is worth knowing."""
        self.said.emit(t("player.failed", why=message)
                       if message else t("player.failed_quietly"))

    def retranslate(self) -> None:
        if not self._clips:
            self.title.setText(t("player.nothing"))
        self.back_button.setToolTip(t("player.back"))
        self.scrub.setToolTip(t("player.position"))
        self.on_button.setToolTip(t("player.forward"))
        self.volume.setToolTip(t("player.volume"))
        self.speed.setToolTip(t("player.speed"))
        self._state_changed(self.player.playbackState())
