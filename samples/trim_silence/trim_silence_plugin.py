"""
Trim silence: cut the dead air off both ends of each recording.

A sample of a plugin that changes audio. It reads each clip's file, writes a
shorter copy beside it, points the clip at the copy and tells the show how
long the clip now runs, so everything after it moves up.
"""
import os

import numpy as np
from pedalboard.io import AudioFile
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from podlibre import fields as F
from podlibre.plugin import Field, Flow, Plugin, Step

STEP = "trim_silence"
RESULT = "silence_trimmed"

#: Quieter than this is silence: room tone on a decent recording sits lower.
THRESHOLD_DBFS = -50.0
#: Left before the first sound and after the last, so a word is not clipped.
KEPT_MS = 150
#: Less than this off a recording is not worth a new file.
WORTH_CUTTING_MS = 50
TRIMMED = ".trimmed"


def _first_sound(samples: np.ndarray, rate: int) -> int | None:
    """The first frame louder than the threshold, or None.

    A second at a time: the whole of an hour's recording at once is several
    more copies of it in memory, to find a place a few seconds in.
    """
    threshold = 10 ** (THRESHOLD_DBFS / 20)
    for start in range(0, samples.shape[1], rate):
        loud = (np.abs(samples[:, start:start + rate]) > threshold).any(axis=0)
        if loud.any():
            return start + int(loud.argmax())
    return None


def sounding(samples: np.ndarray, rate: int) -> tuple[int, int]:
    """``(first, last + 1)`` frames to keep of ``(channels, frames)`` samples.

    The whole of it when nothing is louder than the threshold: a recording
    that is silence throughout is somebody's to look at, not to empty.
    """
    frames = samples.shape[1]
    first = _first_sound(samples, rate)
    if first is None:
        return 0, frames
    # The same search from the other end, on a view of it read backwards.
    last = frames - 1 - _first_sound(samples[:, ::-1], rate)
    kept = round(KEPT_MS * rate / 1000)
    return max(0, first - kept), min(frames, last + 1 + kept)


def trimmed_name(source: str) -> str:
    """Where the trimmed copy of *source* goes: beside it. A copy that is
    already one is written over rather than trimmed into a second."""
    root = os.path.splitext(source)[0]
    return root + ("" if root.endswith(TRIMMED) else TRIMMED) + ".wav"


class TrimSilencePlugin(Plugin):
    """Cuts the silence off the start and the end of each recording."""

    name = "Trim silence"
    identifier = "org.podlibre.samples.trim_silence"
    author = "Podlibre"
    version = "0.1.0"
    date = "2026-12-11"
    homepage = "https://codeberg.org/adaures/Podlibre"

    uses = ["audio"]

    #: Waits for audio, and is done once it has said what it cut.
    steps = [Step(STEP, phase="prepare", icon="scissors",
                  requires=["audio_file"], produces=[RESULT])]

    fields = [Field(RESULT, on="episode", type="text", shared=True)]

    #: After the filters: they start from the recording as it was imported,
    #: so running them again brings the silence back.
    workflows = [Flow("with_trimming", "With trimming", scope="episode",
                      steps=["import_audio", "filter_audio", STEP,
                             "metadata"])]

    def build(self):
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        title = QLabel(self.name)
        title.setObjectName("ScreenTitle")
        column.addWidget(title)
        explanation = QLabel(self.t("screen.explanation"))
        explanation.setObjectName("ScreenSubtitle")
        explanation.setWordWrap(True)
        column.addWidget(explanation)

        trim = QPushButton(self.t("screen.trim"))
        trim.setProperty("variant", "primary")
        self.mark(trim, "scissors")
        trim.clicked.connect(lambda: self.start(STEP))
        column.addWidget(trim, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch(1)
        return page

    def run(self, step):
        """On a worker thread: one recording at a time, and stoppable."""
        show, episode_id = self.show, self.episode_id
        if show is None or episode_id is None:
            return
        clips = show.clips(episode_id)
        if not clips:
            self.say(self.t("no_audio"))
            return

        cut_ms = 0          # off the recordings so far, so later ones move up
        with self.working(self.t("task.trimming"), total=len(clips)) as work:
            for number, clip in enumerate(clips, start=1):
                if work.stopped:
                    break
                with AudioFile(clip.path) as handle:
                    rate = int(handle.samplerate)
                    samples = handle.read(handle.frames)
                first, last = sounding(samples, rate)
                lost_ms = round((samples.shape[1] - (last - first))
                                * 1000 / rate)
                # Before this one's own cut is counted: it moves up by what
                # came off the ones before it.
                start_ms = clip.start_ms - cut_ms
                duration_ms = clip.duration_ms
                if lost_ms >= WORTH_CUTTING_MS:
                    written = trimmed_name(clip.source)
                    kept = samples[:, first:last]
                    with AudioFile(os.path.join(show.directory, written), "w",
                                   rate, kept.shape[0]) as handle:
                        handle.write(kept)
                    show.set_clip_source(clip.id, written)
                    duration_ms = round(kept.shape[1] * 1000 / rate)
                    # A copy somebody made of the recording, now replaced.
                    # The recording itself is kept.
                    if clip.source not in (clip.original, written):
                        os.remove(clip.path)
                    cut_ms += lost_ms
                if (start_ms, duration_ms) != (clip.start_ms,
                                               clip.duration_ms):
                    show.set_clip_span(clip.id, start_ms=start_ms,
                                       duration_ms=duration_ms)
                work.step(number, os.path.basename(clip.source))

        said = self.t("result", seconds=f"{cut_ms / 1000:.1f}")
        show.set_fields(F.EPISODE, episode_id, {
            RESULT: said,
            "duration": round(max(clip.start_ms + clip.duration_ms
                                  for clip in show.clips(episode_id)) / 1000)})
        self.say(said)
