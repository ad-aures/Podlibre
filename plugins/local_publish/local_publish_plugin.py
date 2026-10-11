"""
Publish to a local folder.

The last two steps of the smallest workflow that is actually a podcast: mix an
episode down to one file, then write a folder holding every episode and the
feed that points at them. Upload that folder anywhere -- a bucket, a web host,
a machine in the corner -- and it is a podcast.

Two things about it are worth knowing before reading the code.

**The feed is written from the field catalogue, not from a list in here.**
Every field that declares an `rss_tag` is written, so a field a plugin
invented reaches listeners' apps without this plugin having heard of it.

**Where the files will live is a property of the podcast**, not of this
machine or of this plugin: it is a field on the show, so it is edited in the
show's own metadata form and travels with the folder when it is copied.
"""
import os
import shutil

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Flow, Plugin, Step

from . import feed, mixdown

#: What the mixdown is called inside the episode's folder. `export.` is what
#: Podlibre looks for when it asks whether an episode has been exported.
EXPORT = "export.mp3"

#: The feed, in the folder you publish.
FEED = "feed.xml"

MIME = "audio/mpeg"

#: Where the files go when the podcast names no folder: `publish`, inside the
#: podcast's own folder. So a podcast can be published the moment an episode
#: is exported, with nothing to set up first, and what is published travels
#: with the show instead of being left on one machine.
DEFAULT_FOLDER = "publish"


def field_of(show, key: str) -> str:
    """One of this plugin's own show fields, or nothing.

    Checked against the catalogue rather than asked for and caught: `build()`
    runs while the plugin is being loaded, which is before Podlibre has
    registered the fields it declares, and a show that has never heard of a
    field raises when asked for it.
    """
    if show is None or show.catalogue.get(F.SHOW, key) is None:
        return ""
    return show.show_field(key) or ""


def folder_for(show) -> str:
    """Where *show* publishes to: what it names, or the default inside it.

    A relative value means "inside the podcast's folder", which is what lets
    the default survive the folder being copied to another machine -- and
    `os.path.join` leaves an absolute choice alone. Normalised because the
    answer is shown to the user, and `./publish/` is a reasonable thing to
    have typed into the field.
    """
    if show is None:
        return ""
    return os.path.normpath(
        os.path.join(show.directory,
                     field_of(show, "publish_to").strip() or DEFAULT_FOLDER))


def published(context) -> bool:
    """Whether the folder this show publishes to holds a feed.

    Asked of the folder rather than remembered: a flag would go on saying
    "published" after the folder was emptied, moved or never arrived.
    """
    folder = folder_for(context.show)
    return bool(folder) and os.path.isfile(os.path.join(folder, FEED))


class LocalPublishPlugin(Plugin):
    """Mix an episode down, and write the whole show as a folder to upload."""

    name = "Publish to a folder"
    identifier = "org.podlibre.local_publish"
    author = "Podlibre"
    version = "1.0.0"
    date = "2026-10-11"
    homepage = "https://codeberg.org/adaures/Podlibre"
    uses = ["files", "audio"]

    steps = [
        Step("export_local", scope="episode", phase="export",
             requires=["audio_file"], icon="save",
             complete=lambda context: context.has_export),
        # The shipped show-scope step, served. One feed covers every
        # episode, so publishing is work on the podcast rather than on one
        # of them -- and a plugin for a host serves the same step.
        Step("publish_show", scope="show", phase="publish", icon="rss",
             complete=published),
    ]

    #: Both belong to the podcast rather than to this installation, so they
    #: are show fields: edited in the show's own form with everything else,
    #: and carried along when the folder is copied to another machine.
    fields = [Field("publish_to", on="show", type="text"),
              Field("base_url", on="show", type="url")]

    workflows = [Flow("minimal", "Minimal", scope="episode",
                      steps=["import_audio", "metadata", "export_local"])]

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
        self.state.setWordWrap(True)
        column.addWidget(self.heading)
        column.addWidget(self.explanation)
        column.addWidget(self.state)

        self.choose = QPushButton(self.t("screen.choose"))
        self.choose.clicked.connect(self.ask_for_a_folder)
        self.publish = QPushButton(self.t("screen.publish"))
        self.publish.setProperty("variant", "primary")
        self.publish.clicked.connect(lambda: self.start("publish_show"))
        row = QHBoxLayout()
        row.addWidget(self.choose)
        row.addWidget(self.publish)
        row.addStretch(1)
        column.addLayout(row)
        column.addStretch(1)
        self._describe()
        return page

    # ---- the page ---------------------------------------------------------
    def ask_for_a_folder(self) -> None:
        """Choose where to publish. On the thread that draws."""
        if self.show is None:
            self.say(self.t("screen.no_show"))
            return
        # The default folder does not exist until something is published, and
        # a dialog opened on a folder that is not there opens nowhere useful.
        start = folder_for(self.show)
        if not os.path.isdir(start):
            start = self.show.directory
        chosen = QFileDialog.getExistingDirectory(
            self.page, self.t("dialog.title"), start)
        if not chosen:
            return
        self.show.set_show_field("publish_to", chosen)
        self._describe()
        self.window.emit_event("show_changed", {"source": self.id})

    def show_changed(self):
        self._describe()

    def episode_opened(self, episode_id, values):
        self._describe()

    def retranslate(self):
        self.heading.setText(self.t("screen.title"))
        self.explanation.setText(self.t("screen.explanation"))
        self.choose.setText(self.t("screen.choose"))
        self.publish.setText(self.t("screen.publish"))
        self._describe()

    def _describe(self) -> None:
        if self.show is None:
            self.state.setText(self.t("screen.no_show"))
            return
        # There is always a folder now -- the podcast's own when it names no
        # other -- so the page says where rather than "nowhere chosen yet".
        self.state.setText(
            self.t("screen.where", folder=folder_for(self.show)) + "\n"
            + self.t("screen.ready", count=len(self._exported())))

    def _exported(self) -> list:
        """The episodes with a mixdown waiting to be published."""
        if self.show is None:
            return []
        out = []
        for episode in self.show.episodes():
            where = os.path.join(self.show.directory, episode.directory, EXPORT)
            if os.path.isfile(where):
                out.append((episode, where))
        return out

    # ---- the work ---------------------------------------------------------
    def run(self, step):
        """**On a worker thread**: encoding and copying are both slow."""
        if self.show is None:
            return
        if step == "export_local":
            self.export_episode()
        elif step == "publish_show":
            self.publish_show()

    def export_episode(self) -> None:
        """Lay the episode's clips end to end and write one MP3 beside them."""
        if self.episode_id is None:
            self.say(self.t("screen.no_episode"))
            return
        clips = self.show.clips(self.episode_id)
        if not clips:
            self.say(self.t("export.nothing"))
            return

        episode = self.show.episode(self.episode_id)
        folder = os.path.join(self.show.directory, episode.directory)
        with self.working(self.t("export.working"), total=2) as work:
            rate = mixdown.rate_of(clips[0].path)
            samples = mixdown.mix([(clip.path, clip.start_ms) for clip in clips],
                                  rate=rate)
            work.step(1)
            if work.stopped:
                return
            mixdown.write(os.path.join(folder, EXPORT), samples, rate)
            work.step(2)
        self.say(self.t("export.done", name=EXPORT))

    def publish_show(self) -> None:
        """Write the folder: one audio file per episode, and the feed."""
        folder = folder_for(self.show)
        episodes = self._exported()
        if not episodes:
            self.say(self.t("publish.nothing"))
            return

        os.makedirs(folder, exist_ok=True)
        base = field_of(self.show, "base_url").strip().rstrip("/")
        items = []
        with self.working(self.t("publish.working"),
                          total=len(episodes) + 1) as work:
            for number, (episode, source) in enumerate(episodes, 1):
                if work.stopped:
                    return
                name = f"{episode.slug}.mp3"
                shutil.copyfile(source, os.path.join(folder, name))
                items.append(self._item(episode, name,
                                        os.path.getsize(source), base))
                work.step(number, name)

            with open(os.path.join(folder, FEED), "w", encoding="utf-8") as out:
                out.write(feed.build(self._channel(), items))
            work.step(len(episodes) + 1, FEED)
        self.say(self.t("publish.done", count=len(episodes), folder=folder))

    # ---- what goes in the feed --------------------------------------------
    def _channel(self) -> list:
        """The show's fields, as the catalogue says they are written."""
        values = self.show.all_fields(F.SHOW, 1)
        return [(d.rss_tag, d.type, values.get(d.key))
                for d in self.show.catalogue.exportable(F.SHOW)]

    def _item(self, episode, name: str, size: int, base: str) -> dict:
        values = self.show.all_fields(F.EPISODE, episode.id)
        if not values.get("guid"):
            # A feed without a guid per item is one every app re-downloads
            # whole each time the file name changes. Written once, kept.
            values["guid"] = f"{self.show.slug}-{episode.slug}"
            self.show.set_field(F.EPISODE, episode.id, "guid", values["guid"])
        return {
            "fields": [(d.rss_tag, d.type, values.get(d.key))
                       for d in self.show.catalogue.exportable(F.EPISODE)],
            "enclosure": {"url": f"{base}/{name}" if base else name,
                          "length": size, "type": MIME},
        }
