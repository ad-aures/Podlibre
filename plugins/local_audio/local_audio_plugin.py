"""
Local audio.

Brings a recording from this machine into an episode: the first step of the
workflow, and the one every audio step after it waits for.

The file is **copied** into the episode's folder rather than pointed at where
it lies. A show is a folder you can move, copy and back up, and a clip that
named somewhere else on this machine would break the moment it travelled.

Nothing is re-encoded on the way in. What you recorded is what the filters
read and what the exporter mixes, which is the only way to keep the original
on disk and the work undoable.

It also plays back what it imported. A page that lists a recording and will
not let you hear it is asking the user to open a file manager to find out
whether the right file arrived, and every step after this one is about audio
nobody has listened to.
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step

#: What pedalboard reads, which is what a podcaster is likely to have.
READABLE = (".wav", ".mp3", ".m4a", ".aiff", ".aif", ".flac", ".ogg")

#: Copied a block at a time so that Stop means stop on a two-hour interview.
BLOCK = 1 << 20

#: Played a block at a time, for the same reason -- and because a recording
#: is as long as the interview was, which is not a thing to read into memory.
#: At 44.1 kHz this is about a fifth of a second, so Stop is immediate.
FRAMES = 8192


def duration_ms(path: str) -> int:
    """How long a recording is, in milliseconds.

    Imported here rather than at the top of the module: reading the length of
    an audio file is the only thing this plugin needs pedalboard for, and the
    Plugins screen describes a plugin by importing it.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        if not handle.samplerate:
            return 0
        return round(handle.frames * 1000 / handle.samplerate)


class LocalAudioPlugin(Plugin):
    """Import a recording from this machine into the open episode."""

    name = "Local audio"
    identifier = "org.podlibre.local_audio"
    author = "Podlibre"
    version = "1.0.0"
    date = "2026-10-11"
    homepage = "https://codeberg.org/adaures/Podlibre"
    uses = ["files", "audio"]

    #: The shipped step, served. Its completion test comes with it: declaring
    #: an id Podlibre ships replaces that activity, so a step that did not
    #: bring its own test would lose the one it had.
    steps = [Step("import_audio", scope="episode", phase="prepare",
                  produces=["audio_file"], icon="upload",
                  complete=lambda context: context.has_audio)]

    #: Where the episode's audio came from, relative to the show's folder.
    #: Declared here because this is what writes it -- the filters require it
    #: and never set it, so a step that required a field nobody defined read
    #: as "not ready" for ever.
    fields = [Field("audio_file", on="episode", type="text")]

    #: The play task while one is running, so the button can stop what it
    #: started. An int, set on the worker and read on the thread that draws.
    _playing = None

    def build(self):
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        self.heading = QLabel(self.t("screen.title"))
        self.heading.setObjectName("ScreenTitle")
        self.explanation = QLabel(self.t("screen.explanation"))
        self.explanation.setObjectName("ScreenSubtitle")
        self.explanation.setWordWrap(True)
        self.state = QLabel("")
        self.state.setObjectName("ScreenSubtitle")
        column.addWidget(self.heading)
        column.addWidget(self.explanation)
        column.addWidget(self.state)

        self.choose = QPushButton(self.t("screen.choose"))
        self.choose.setProperty("variant", "primary")
        self.choose.clicked.connect(self.ask_for_a_file)
        self.mark(self.choose, "file")
        self.play = QPushButton(self.t("screen.play"))
        self.play.clicked.connect(self.play_or_stop)
        # Importing was a one-way door: a second recording joins the first,
        # so the wrong file could be added to and never taken away.
        self.forget = QPushButton(self.t("screen.forget"))
        self.forget.clicked.connect(self.forget_the_audio)
        self.mark(self.forget, "remove")
        row = QHBoxLayout()
        row.addWidget(self.choose)
        row.addWidget(self.play)
        row.addWidget(self.forget)
        row.addStretch(1)
        column.addLayout(row)
        column.addStretch(1)
        self._describe()
        return page

    # ---- the page ---------------------------------------------------------
    def ask_for_a_file(self) -> None:
        """Choose a recording. On the thread that draws, because a file
        chooser is a window: the copying is what goes on a thread."""
        if self.show is None or self.episode_id is None:
            self.say(self.t("screen.no_episode"))
            return
        chosen, _filter = QFileDialog.getOpenFileName(
            self.page, self.t("dialog.title"), os.path.expanduser("~"),
            f"{self.t('dialog.audio')} (*{' *'.join(READABLE)})")
        if not chosen:
            return
        self._chosen = chosen
        self.start("import_audio")

    def episode_opened(self, episode_id, values):
        self._describe()

    def episode_closed(self):
        self._describe()

    def show_changed(self):
        self._describe()

    def retranslate(self):
        self.heading.setText(self.t("screen.title"))
        self.explanation.setText(self.t("screen.explanation"))
        self.choose.setText(self.t("screen.choose"))
        self.forget.setText(self.t("screen.forget"))
        self._describe()

    def play_or_stop(self) -> None:
        """Listen to what the episode has, or stop listening.

        One button, because it is one thing. The task also has a Stop on the
        Tasks screen, but somebody who pressed Play here looks here.
        """
        if self._playing is not None:
            if self.tasks is not None:
                self.tasks.cancel(self._playing)
            return
        if not self._clips():
            self.say(self.t("screen.nothing"))
            return
        self.play.setText(self.t("screen.stop"))
        self.mark(self.play, "stop")
        self.start("play")

    def forget_the_audio(self) -> None:
        """Take the recording off the episode, and delete the copy it made.

        On the thread that draws: it asks first, and what it does afterwards
        is remove a handful of rows and delete one file per clip.

        The copy, not the original. The import copies into the episode's
        folder, so the file this deletes is the episode's own and the
        recording it was made from is where the user left it.
        """
        clips = self._clips()
        if not clips:
            return
        asked = QMessageBox.question(self.page, self.t("screen.forget"),
                                     self.t("forget.sure", count=len(clips)))
        if asked != QMessageBox.StandardButton.Yes:
            return
        for clip in clips:
            try:
                if os.path.isfile(clip.path):
                    os.remove(clip.path)
            except OSError as exc:
                # The episode still stops claiming it -- what it is made of
                # is this plugin's to say -- but a file left behind is a file
                # the user has to go and find, so it is said out loud.
                self.say(self.t("forget.kept", name=os.path.basename(clip.source),
                                why=exc.strerror or str(exc)))
            self.show.remove_clip(clip.id)
        self.show.set_fields(F.EPISODE, self.episode_id,
                             {"audio_file": "", "duration": None})
        self.say(self.t("forget.done", count=len(clips)))
        self.tell_everyone()

    def _describe(self) -> None:
        """Say what the open episode already has, which is the one thing a
        user opening this step wants to know."""
        clips = self._clips()
        self.play.setEnabled(bool(clips))
        self.forget.setEnabled(bool(clips))
        self.play.setText(self.t("screen.stop") if self._playing is not None
                          else self.t("screen.play"))
        # One button saying two things, so it is marked with the one it says.
        self.mark(self.play, "stop" if self._playing is not None else "play")
        if not clips:
            self.state.setText(self.t("screen.nothing"))
            return
        self.state.setText("\n".join(
            self.t("screen.clip", name=os.path.basename(clip.source),
                   length=F.spoken(round(clip.duration_ms / 1000)))
            for clip in clips))

    def _clips(self) -> list:
        if self.show is None or self.episode_id is None:
            return []
        try:
            return self.show.clips(self.episode_id)
        except Exception:                                   # noqa: BLE001
            return []

    # ---- the work ---------------------------------------------------------
    def run(self, step):
        """**On a worker thread**: both of these are as long as the audio is."""
        if step == "play":
            self.play_the_audio()
        else:
            self.import_the_file()

    def import_the_file(self) -> None:
        """Copy the chosen file in, and put it on the episode.

        **On a worker thread.** A recording is hundreds of megabytes and lives
        on whatever disk the user keeps their recordings on.
        """
        source = getattr(self, "_chosen", "")
        if not source or self.show is None or self.episode_id is None:
            return
        self._chosen = ""

        episode = self.show.episode(self.episode_id)
        folder = os.path.join(self.show.directory, episode.directory)
        os.makedirs(folder, exist_ok=True)
        name = self._free_name(folder, source)
        destination = os.path.join(folder, name)

        total = max(1, os.path.getsize(source))
        with self.working(self.t("import.working"), total=total) as work:
            copied = 0
            with open(source, "rb") as reading, open(destination, "wb") as writing:
                while True:
                    if work.stopped:
                        # A half-copied file is not audio. Taking it away is
                        # what makes Stop mean stop rather than leave a mess.
                        writing.close()
                        os.remove(destination)
                        return
                    block = reading.read(BLOCK)
                    if not block:
                        break
                    writing.write(block)
                    copied += len(block)
                    work.step(copied, name)

            length = self._measure(destination, name)
            relative = os.path.join(episode.directory, name)
            self.show.add_clip(self.episode_id, relative, length,
                               start_ms=self._after_the_last_clip())
            self.show.set_fields(F.EPISODE, self.episode_id, {
                "audio_file": relative,
                "duration": round(length / 1000)})
        self.say(self.t("import.done", name=name))

    def play_the_audio(self) -> None:
        """Play the episode's clips, in the order the page lists them.

        **On a worker thread.** In order rather than mixed down: this is the
        page where a recording arrives, and the question it answers is
        whether the file that arrived is the right one. Laying clips out
        against the clock is the exporter's job.
        """
        try:
            import sounddevice
        except (ImportError, OSError) as exc:
            # PortAudio is a system library. A machine without it can still
            # do everything else here, so this is a sentence rather than a
            # plugin that refuses to load.
            raise RuntimeError(self.t("play.unavailable")) from exc

        clips = self._clips()
        task = self.tasks.current() if self.tasks is not None else None
        self._playing = task.id if task is not None else None
        try:
            # The same string Podlibre already named the task with when it
            # started the thread, rather than a second one saying it again.
            with self.working(self.t("activity.play.title"),
                              total=sum(c.duration_ms for c in clips)) as work:
                played = 0
                for clip in clips:
                    if work.stopped:
                        break
                    played = self._play_one(sounddevice, clip, work, played)
        finally:
            # Whatever happened, the button must stop saying Stop. Written
            # from this thread for the same reason `say` is: a label is the
            # only thing touched, and the alternative is a plugin that needs
            # its own signal to put a word back.
            self._playing = None
            self._describe()

    def _play_one(self, sounddevice, clip, work, played: int) -> int:
        """One clip, a block at a time. Gives back the milliseconds so far."""
        from pedalboard.io import AudioFile

        # `clip.path` rather than the show folder joined to `clip.source`:
        # where a clip really is, is the model's answer to give.
        name = os.path.basename(clip.source)
        with AudioFile(clip.path) as handle:
            with sounddevice.OutputStream(samplerate=handle.samplerate,
                                          channels=handle.num_channels,
                                          dtype="float32") as stream:
                while not work.stopped:
                    block = handle.read(FRAMES)
                    frames = block.shape[1]
                    if not frames:
                        break
                    # pedalboard reads channels first and sounddevice writes
                    # frames first; a transposed view is not contiguous, and
                    # a copy of a fifth of a second is nothing.
                    stream.write(block.T.copy())
                    played += round(frames * 1000 / handle.samplerate)
                    work.step(played, name)
        return played

    def _measure(self, path: str, name: str) -> int:
        """How long the copy is -- and no copy at all if it is not audio.

        pedalboard raises rather than returning nothing when handed a file
        that is not audio, and a copy left behind after a failed import is a
        file the user has to go and find.
        """
        try:
            length = duration_ms(path)
        except Exception as exc:                            # noqa: BLE001
            os.remove(path)
            raise ValueError(self.t("import.unreadable", name=name)) from exc
        if length <= 0:
            os.remove(path)
            raise ValueError(self.t("import.unreadable", name=name))
        return length

    def _after_the_last_clip(self) -> int:
        """Where a second import starts, so it follows rather than overlaps."""
        return max((clip.start_ms + clip.duration_ms
                    for clip in self._clips()), default=0)

    @staticmethod
    def _free_name(folder: str, source: str) -> str:
        """The source's own name, kept distinct from what is already there.

        Its own name rather than one made up, because the folder is the user's
        to look at: a recording called `interview-take-2.wav` should still be
        called that after it is imported.
        """
        stem, extension = os.path.splitext(os.path.basename(source))
        name = f"{stem}{extension}"
        number = 2
        while os.path.exists(os.path.join(folder, name)):
            name = f"{stem}-{number}{extension}"
            number += 1
        return name
