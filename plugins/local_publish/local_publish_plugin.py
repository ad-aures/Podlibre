"""
Publish to a local folder.

The last step of the smallest workflow that is actually a podcast: mix every
episode down to one file, then write a folder holding those files and the feed
that points at them. Upload that folder anywhere -- a bucket, a web host, a
machine in the corner -- and it is a podcast.

One step, not two. Exporting the episodes used to be a step of its own, and it
was the same step: it wrote files that nothing but publishing reads, publishing
refused to run until it had, and a user who had done only the first had a
folder of audio and a podcast that was still not published.

It is the podcast's step rather than an episode's. One feed covers every
episode, and where the files go is a field on the show, so an episode on its
own has nothing to publish and nowhere to export to.

Two things about it are worth knowing before reading the code.

**The feed is written from the field catalogue, not from a list in here.**
Every field that declares an `rss_tag` is written, so a field a plugin
invented reaches listeners' apps without this plugin having heard of it.

**Where the files will live is a property of the podcast**, not of this
machine or of this plugin: it is a field on the show, so it is edited in the
show's own metadata form and travels with the folder when it is copied.

**A field may hold a file instead of an address.** A cover chosen on this
machine, a transcript the importer fetched: the file is copied into the
published folder and the feed is given the address it will have there, which
is what the enclosure has always been.
"""
import collections
import json
import mimetypes
import os
import shutil

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Flow, Plugin, Step
from podlibre.show import beside

from . import feed, mixdown

#: What the mixdown is called inside the episode's folder. `export.` is what
#: Podlibre looks for when it asks whether an episode has been exported.
EXPORT = "export.mp3"

#: What the export beside it was made from, written next to it. Deliberately
#: not named `export.` anything: that prefix is how Podlibre finds the export
#: itself, and a second file answering to it would be published as the audio.
STAMP = ".export-stamp"

#: The feed, in the folder you publish.
FEED = "feed.xml"

#: What an enclosure is called when nothing better can be worked out from the
#: file's name. The bundled exporter writes MP3; another may not.
MIME = "audio/mpeg"

#: What encoding a millisecond of audio costs against reading one, measured
#: at 22.6 seconds against 5.8 on a 56-minute MP3. The two phases are counted
#: in the same task, so without a weight the bar would stand still through
#: four fifths of the work and then race.
ENCODING_SHARE = 4

#: The field types whose value can be a file rather than an address. Named,
#: so a description that happens to read like a path is still a description.
FILES = ("image", "url")

#: Where a publish is going: the folder, and the address it will answer to
#: once uploaded. Both are read from the show once and carried together,
#: because every file written needs the pair -- the folder to be copied into
#: and the address to be named by in the feed.
Upload = collections.namedtuple("Upload", "folder base")

#: Where the files go when the podcast names no folder: `publish`, inside the
#: podcast's own folder. So a podcast can be published the moment an episode
#: is exported, with nothing to set up first, and what is published travels
#: with the show instead of being left on one machine.
DEFAULT_FOLDER = "publish"


def stamp_of(clips) -> str:
    """What an episode's export is made from, as one line of JSON.

    The clips in the order they play, where each one starts and how long it
    is, and the size and modification time of every file behind them. The
    files as well as the rows, because a recording re-imported under the
    name it had, or rewritten in place by a filter, leaves the show file
    saying exactly what it said before.

    A clip whose file has gone reads as `null`, which never matches the
    stamp written when it was there: an export is re-made and the failure
    is reported, rather than an episode made of a missing file being
    published as though it were current.
    """
    def about(clip):
        try:
            info = os.stat(clip.path)
        except OSError:
            return None
        return [clip.source, clip.start_ms, clip.duration_ms,
                info.st_size, info.st_mtime_ns]

    # The name of the file as well: another exporter, or this one writing
    # another format, is another export and not this one made again.
    return json.dumps([EXPORT] + [about(clip) for clip in clips],
                      separators=(",", ":"))


def copy_over(source: str, target: str) -> bool:
    """Copy *source* to *target* unless the file there is already it.

    Says whether anything was copied. The same size, and a copy made after
    the file it was made from: `copyfile` keeps the content and not the
    time, so a published copy's own time is when it was published, which is
    after its export was written and stays after it until that export is
    written again.

    Strictly after rather than at the same moment, because a publish folder
    can be a USB stick and a FAT one keeps times to two seconds: a tie reads
    as "copy it again", which costs a copy, where the other way round costs
    an episode that was never published.

    A thousand episodes is a thousand files, and copying the lot to publish
    the one that changed is the whole publish once the encoding is skipped.
    """
    try:
        made, there = os.stat(source), os.stat(target)
    except OSError:
        shutil.copyfile(source, target)     # not there, or not readable
        return True
    if made.st_size == there.st_size and there.st_mtime_ns > made.st_mtime_ns:
        return False
    shutil.copyfile(source, target)
    return True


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

    #: The shipped show-scope step, served. One feed covers every episode, so
    #: publishing is work on the podcast rather than on one of them -- and a
    #: plugin for a host serves the same step.
    steps = [Step("publish_show", scope="show", phase="publish", icon="rss",
                  complete=published)]

    #: Both belong to the podcast rather than to this installation, so they
    #: are show fields: edited in the show's own form with everything else,
    #: and carried along when the folder is copied to another machine.
    fields = [Field("publish_to", on="show", type="text"),
              Field("base_url", on="show", type="url")]

    workflows = [Flow("minimal", "Minimal", scope="episode",
                      steps=["import_audio", "metadata"])]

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
        self.mark(self.choose, "folder")
        self.publish = QPushButton(self.t("screen.publish"))
        self.publish.setProperty("variant", "primary")
        self.publish.clicked.connect(lambda: self.start("publish_show"))
        # The same mark the step carries in the workflow: what comes out of
        # this button is a feed.
        self.mark(self.publish, "rss")
        # What was published is files, and the thing to do with them is
        # upload them: this is the way to the folder they are in, beside the
        # button that wrote it, rather than a path to copy out of a sentence.
        self.reveal = QPushButton(self.t("screen.reveal"))
        self.reveal.clicked.connect(self.open_the_folder)
        self.mark(self.reveal, "folder")
        # Choosing could only ever name another folder. Going back to the
        # podcast's own meant knowing that an empty field means the default
        # and emptying it in the show's form.
        self.forget = QPushButton(self.t("screen.forget"))
        self.forget.setToolTip(self.t("screen.forget_hint"))
        self.forget.clicked.connect(self.forget_the_folder)
        self.mark(self.forget, "remove")
        row = QHBoxLayout()
        row.addWidget(self.choose)
        row.addWidget(self.publish)
        row.addWidget(self.reveal)
        row.addWidget(self.forget)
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

    def forget_the_folder(self) -> None:
        """Publish inside the podcast's own folder again.

        Nothing on disk is touched: this is where the next publish writes,
        and what was published already stays where it was put.
        """
        if self.show is None or not field_of(self.show, "publish_to"):
            return
        self.show.set_show_field("publish_to", "")
        self._describe()
        self.window.emit_event("show_changed", {"source": self.id})

    def open_the_folder(self) -> None:
        """Show the published folder in the desktop's file manager."""
        folder = folder_for(self.show)
        if not folder or not os.path.isdir(folder):
            # It is made by publishing, so until then there is nothing to
            # open. Said rather than done, because opening the parent instead
            # looks like the application went to the wrong place.
            self.say(self.t("screen.not_yet"))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        self.say(folder)

    def show_changed(self):
        # Not `episode_opened` as well: this page says where the podcast
        # publishes and how many episodes are ready, neither of which turns
        # on which episode is open -- and working it out means asking the
        # folder of every episode in the show.
        self._describe()

    def retranslate(self):
        self.heading.setText(self.t("screen.title"))
        self.explanation.setText(self.t("screen.explanation"))
        self.choose.setText(self.t("screen.choose"))
        self.publish.setText(self.t("screen.publish"))
        self.reveal.setText(self.t("screen.reveal"))
        self.forget.setText(self.t("screen.forget"))
        self.forget.setToolTip(self.t("screen.forget_hint"))
        self._describe()

    def _describe(self) -> None:
        if self.show is None:
            self.state.setText(self.t("screen.no_show"))
            self.forget.setEnabled(False)
            return
        # Off while the podcast publishes into its own folder: there is no
        # choice to take back.
        self.forget.setEnabled(bool(field_of(self.show, "publish_to").strip()))
        # There is always a folder now -- the podcast's own when it names no
        # other -- so the page says where rather than "nowhere chosen yet".
        folder = folder_for(self.show)
        # Off until there is a folder to open: the default one does not exist
        # until the first publish writes it.
        self.reveal.setEnabled(os.path.isdir(folder))
        self.state.setText(
            self.t("screen.where", folder=folder) + "\n"
            + self.t("screen.ready", count=len(self._exported())))

    def _exported(self) -> list:
        """The episodes with a mixdown waiting to be published, and where it is.

        Asked of the show rather than worked out here, so what is published is
        the same file the rest of Podlibre counts as the episode's export --
        whatever extension the exporter that wrote it chose.
        """
        if self.show is None:
            return []
        found = [(episode, self.show.export_path(episode.id))
                 for episode in self.show.episodes()]
        return [(episode, where) for episode, where in found
                if where is not None]

    # ---- the work ---------------------------------------------------------
    def run(self, step):
        """**On a worker thread**: encoding and copying are both slow."""
        if self.show is None:
            return
        if self.export_episodes():
            self.write_the_folder()

    def export_episodes(self) -> bool:
        """Lay each episode's clips end to end and write one MP3 beside them.

        Says whether to go on and publish. Stopping here stops that too: what
        it would copy is what this was making.

        An episode with nothing recorded is simply not exported, and a podcast
        where none of them has anything is left to the publishing to refuse --
        that is where a message about an empty podcast belongs, and saying it
        twice for one click would be saying it twice.

        Only the episodes whose export is not already what their clips say
        it should be. It used to be every episode with audio, every time,
        because a clip added or trimmed left no trace that could tell a
        current export from a stale one -- so a podcast with a back
        catalogue paid to encode all of it to change one word in the newest
        episode. There is a trace now: `stamp_of` writes one beside each
        export, and an episode whose stamp has not moved is left alone.
        """
        recorded = [(episode, self.show.clips(episode.id))
                    for episode in self.show.episodes()]
        for episode, clips in recorded:
            if not clips:
                self._forget_export(episode)
        recorded = [(episode, clips) for episode, clips in recorded if clips]
        if not recorded:
            return True
        # Before the task is opened: with nothing to encode there is no work
        # to watch, and a progress bar that appears and vanishes says that
        # something was done.
        recorded = [(episode, clips) for episode, clips in recorded
                    if not self.is_current(episode, clips)]
        if not recorded:
            return True

        # Counted in milliseconds of audio rather than in episodes: with one
        # episode, counting episodes meant a bar that read 0% for half a
        # minute and then 100%, which is a bar that says nothing.
        laying = [(episode, clips,
                   sum(clip.duration_ms for clip in clips),
                   max(clip.start_ms + clip.duration_ms for clip in clips))
                  for episode, clips in recorded]
        total = sum(read + write * ENCODING_SHARE
                    for _episode, _clips, read, write in laying)
        with self.working(self.t("export.working"), total=total) as work:
            done = 0
            for episode, clips, read_ms, write_ms in laying:
                if work.stopped:
                    return False
                folder = os.path.join(self.show.directory, episode.directory)
                target = os.path.join(folder, EXPORT)
                rate = mixdown.rate_of(clips[0].path)
                samples = mixdown.mix(
                    [(clip.path, clip.start_ms) for clip in clips], rate=rate,
                    progress=self._counting(work, done, 1, rate, episode))
                if samples is None:
                    return False
                done += read_ms
                if not mixdown.write(
                        target, samples, rate,
                        progress=self._counting(work, done, ENCODING_SHARE,
                                                rate, episode)):
                    # A part-encoded MP3 is not an export, and one left
                    # behind is a file the next publish would copy as if it
                    # were the episode.
                    os.remove(target)
                    return False
                # After the file is whole, so a stamp never describes a
                # mixdown that was stopped half way through being written.
                with open(os.path.join(folder, STAMP), "w",
                          encoding="utf-8") as kept:
                    kept.write(stamp_of(clips))
                done += write_ms * ENCODING_SHARE
                work.step(done, episode.title)
        return True

    def _forget_export(self, episode) -> None:
        """Delete the export of an episode that has no audio any more.

        Only one this plugin wrote, which its stamp says: left there, it
        went on being published from a recording the episode had lost.
        """
        where = self.show.export_path(episode.id)
        if where is None:
            return
        stamp = os.path.join(os.path.dirname(where), STAMP)
        if os.path.isfile(stamp):
            os.remove(where)
            os.remove(stamp)

    def is_current(self, episode, clips) -> bool:
        """Whether the export beside *episode* is still what its clips say.

        An export written before this stamp existed has none, so it reads as
        out of date and is made once more. That is the right way round: the
        one thing worse than encoding an episode nobody touched is
        publishing one somebody did.
        """
        where = self.show.export_path(episode.id)
        if where is None:
            return False
        try:
            with open(os.path.join(os.path.dirname(where), STAMP),
                      encoding="utf-8") as kept:
                return kept.read() == stamp_of(clips)
        except OSError:
            return False

    def _counting(self, work, base: int, weight: int, rate: int, episode):
        """A `progress` callback for `mixdown`, counted for the task.

        Frames become milliseconds of audio, weighted by what the phase
        costs; *base* is the work finished before this phase began.

        It also carries Stop into the middle of an encode. Before, the only
        place Stop was read was between episodes, so a podcast with one
        episode could not be stopped at all -- and the one with an hour in it
        is exactly the one somebody wants to stop.
        """
        def report(frames: int) -> bool:
            work.step(base + round(frames * 1000 / rate) * weight,
                      episode.title)
            return not work.stopped
        return report

    def write_the_folder(self) -> None:
        """Write the folder: one audio file per episode, and the feed.

        A second task rather than a second half of the first, because each is
        long enough to be worth stopping on its own.
        """
        folder = folder_for(self.show)
        episodes = self._exported()
        if not episodes:
            self.say(self.t("publish.nothing"))
            return

        os.makedirs(folder, exist_ok=True)
        where = Upload(folder,
                       field_of(self.show, "base_url").strip().rstrip("/"))
        # Asked once rather than per episode: it sorts the whole catalogue,
        # and the answer is the same for every item in the feed.
        written = self.show.catalogue.exportable(F.EPISODE)
        items, guids = [], {}
        with self.working(self.t("publish.working"),
                          total=len(episodes) + 1) as work:
            for number, (episode, source) in enumerate(episodes, 1):
                if work.stopped:
                    return
                name = episode.slug + os.path.splitext(source)[1]
                copy_over(source, os.path.join(folder, name))
                items.append(self._item(episode, name,
                                        os.path.getsize(source),
                                        where, written, guids))
                work.step(number, name)
            for episode_id, guid in guids.items():
                self.show.set_fields(F.EPISODE, episode_id, {"guid": guid})

            # Made before the file is opened: opening empties it, and a
            # feed that could not be made left an empty one behind.
            document = feed.build(self._channel(where), items)
            with open(os.path.join(folder, FEED), "w", encoding="utf-8") as out:
                out.write(document)
            work.step(len(episodes) + 1, FEED)
        self.say(self.t("publish.done", count=len(episodes), folder=folder))

    # ---- what goes in the feed --------------------------------------------
    def _channel(self, where) -> list:
        """The show's fields, as the catalogue says they are written."""
        values = self.show.all_fields(F.SHOW, 1)
        return self._written_fields(self.show.catalogue.exportable(F.SHOW),
                                    values, where, "")

    def _written_fields(self, definitions, values: dict, where,
                        prefix: str) -> list:
        """``[(tag, type, value), …]``, the local files published as well.

        A value naming a file in the podcast's folder is copied in beside the
        audio and replaced by the address it will have; a URL, or a path
        naming no file, is written as it stands. Named after the field and
        not the file, because the folder is flat and two episodes may both
        have arrived with a `cover.png`.
        """
        out = []
        for definition in definitions:
            value = values.get(definition.key)
            if definition.type in FILES and isinstance(value, str):
                source = beside(self.show.directory, value)
                if os.path.isfile(source):
                    name = (prefix + definition.key
                            + os.path.splitext(source)[1])
                    copy_over(source, os.path.join(where.folder, name))
                    value = (f"{where.base}/{name}" if where.base else name)
            out.append((definition.rss_tag, definition.type, value))
        return out

    def _item(self, episode, name: str, size: int, where,
              written, guids: dict) -> dict:
        """One item of the feed. Any guid it invents is left in *guids*."""
        values = self.show.all_fields(F.EPISODE, episode.id)
        if not values.get("guid"):
            # A feed without a guid per item is one every app re-downloads
            # whole each time the file name changes. Written once, kept --
            # and handed back to be written with the others, because a commit
            # per episode is a commit per episode.
            values["guid"] = f"{self.show.slug}-{episode.slug}"
            guids[episode.id] = values["guid"]
        return {
            # Slug-prefixed for the same reason its audio is: one flat folder.
            "fields": self._written_fields(written, values, where,
                                           episode.slug + "-"),
            # From the file's own name: another exporter may have written
            # something that is not an MP3, and an enclosure that lies about
            # its type is one some apps refuse to play.
            "enclosure": {"url": (f"{where.base}/{name}"
                                  if where.base else name),
                          "length": size,
                          "type": mimetypes.guess_type(name)[0] or MIME},
        }
