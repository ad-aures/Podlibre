"""
RSS Import.

Brings a podcast somebody already publishes into Podlibre, from its feed.

The division of labour is the interesting part. Parsing lives in :mod:`feed`,
which reads the field catalogue and nothing else of Podlibre, and is tested
against saved documents with no network and no show file. Everything here is
the part that touches Podlibre: the page, the folder, and the writing.

What it makes is a **new** podcast. `import_show` is a step of the
application's own workflow and the home page is not inside one, so there is no
show to write into -- this makes the folder, the show file and the library
entry, and then opens it. Reading a feed again later to pick up what has been
published since is not here; the address is kept on the show and every episode
keeps its `guid`, which is what that would need.

Two rules of the architecture shape the rest of it. A widget may only be
touched by the thread that made it, so the address, the selection and the
folder are all read on the thread that draws and handed to the work; and
`run()` is always on a worker thread, so anything going back to the window --
the list of episodes, opening the finished show -- goes through `drawing()`.
"""
import os

import requests
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step
from podlibre.show import Show, slugify

from . import feed

#: How much of a download is read at a time, so that Stop means stop during a
#: two-hour interview rather than at the end of it.
BLOCK = 1 << 16


def duration_ms(path: str) -> int:
    """How long an audio file is, in milliseconds.

    pedalboard is imported inside the function rather than at the top of the
    module: the Plugins screen describes a plugin by importing it, and this is
    the only thing here that needs it.

    Local audio has the same six lines. Plugins do not import one another --
    that is the rule which lets any of them be removed without the others
    noticing -- so the alternative to this copy is Podlibre growing an audio
    module of its own for two callers, which is a larger thing to own than six
    lines said twice.
    """
    from pedalboard.io import AudioFile

    with AudioFile(path) as handle:
        if not handle.samplerate:
            return 0
        return round(handle.frames * 1000 / handle.samplerate)


class RssImportPlugin(Plugin):
    """Make a podcast from a feed somebody else publishes."""

    name = "RSS Import"
    identifier = "org.podlibre.rss_import"
    author = "Podlibre"
    version = "1.0.0"
    date = "2026-10-19"

    #: Where to read more about it. Shown on the Plugins screen.
    homepage = "https://codeberg.org/adaures/Podlibre"
    #: The feed and the enclosures come over the network; the folder the
    #: podcast is made in is somewhere the user chose, outside any show.
    uses = ["network", "files", "audio"]

    #: The id matches one Podlibre ships, so this replaces that step rather
    #: than appearing beside it.
    steps = [Step("import_show", scope="application", phase="start",
                  icon="download")]

    #: Where this podcast came from, which no shipped field says: `link` is
    #: the site and `new_feed_url` is where a feed moved to. The feed's own id
    #: for an episode needs no field of its own -- `guid` is shipped, and an
    #: imported show that is published again keeps its episodes' identity
    #: because the publisher writes that field back out.
    fields = [Field("source_feed", on="show", type="url")]

    # ---- the page --------------------------------------------------------
    def build(self):
        #: The feed last read, so Import does not fetch and parse it again.
        self.feed = None
        #: Read from the widgets on the thread that draws and handed to the
        #: work: the address asked for, the episodes chosen, and where the
        #: podcast is to be made.
        self.asked = ""
        self.wanted = ()
        self.folder = ""

        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        self.heading = QLabel(self.t("import.heading"))
        self.heading.setObjectName("ScreenTitle")
        self.explanation = QLabel(self.t("import.explanation"))
        self.explanation.setObjectName("ScreenSubtitle")
        self.explanation.setWordWrap(True)
        column.addWidget(self.heading)
        column.addWidget(self.explanation)

        self.address_label = QLabel(self.t("import.feed_label"))
        self.address = QLineEdit()
        self.address.setPlaceholderText("https://example.com/feed.xml")
        self.address.returnPressed.connect(self.ask_for_the_feed)
        self.read_button = QPushButton(self.t("import.read"))
        self.read_button.clicked.connect(self.ask_for_the_feed)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.address, 1)
        row.addWidget(self.read_button)
        column.addWidget(self.address_label)
        column.addLayout(row)

        self.found_label = QLabel(self.t("import.found"))
        self.episodes = QListWidget()
        self.episodes.setObjectName("Card")
        self.episodes.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection)
        column.addWidget(self.found_label)
        column.addWidget(self.episodes, 1)

        self.import_button = QPushButton(self.t("import.do_it"))
        self.import_button.setProperty("variant", "primary")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self.ask_where_to_put_it)
        column.addWidget(self.import_button)
        return page

    def retranslate(self):
        self.heading.setText(self.t("import.heading"))
        self.explanation.setText(self.t("import.explanation"))
        self.address_label.setText(self.t("import.feed_label"))
        self.read_button.setText(self.t("import.read"))
        self.found_label.setText(self.t("import.found"))
        self.import_button.setText(self.t("import.do_it"))

    # ---- what the two buttons do, on the thread that draws ---------------
    def ask_for_the_feed(self) -> None:
        """Read the address out of the field and go and fetch it."""
        self.asked = self.address.text().strip()
        if self.asked:
            self.start("read")

    def ask_where_to_put_it(self) -> None:
        """Choose a folder for the new podcast, then import into it.

        On the thread that draws, because a folder chooser is a window and
        because the selection is a widget's; the fetching and the writing are
        what goes on a thread. It is also the last point at which the user can
        change their mind, which is why the dialog is here rather than first.
        """
        if self.feed is None:
            return
        chosen = tuple(item.data(Qt.ItemDataRole.UserRole)
                       for item in self.episodes.selectedItems())
        folder = QFileDialog.getExistingDirectory(
            self.page, self.t("import.where"), os.path.expanduser("~"))
        if not folder:
            return
        self.wanted, self.folder = chosen, folder
        self.start("import_show")

    def show_feed(self, parsed) -> None:
        """List what the feed holds, so the user can choose from it."""
        self.episodes.clear()
        for episode in parsed["episodes"]:
            item = QListWidgetItem(episode.get("title") or "(untitled)")
            item.setData(Qt.ItemDataRole.UserRole, episode.get("guid"))
            detail = " · ".join(str(episode.get(key)) for key in
                                ("pub_date", "duration") if episode.get(key))
            if detail:
                item.setToolTip(detail)
            self.episodes.addItem(item)
        self.import_button.setEnabled(bool(parsed["episodes"]))
        self.say(self.t("import.found_count", count=len(parsed["episodes"])))

    # ---- the work, on a worker thread ------------------------------------
    def run(self, step):
        """Both halves: reading a feed, and writing a podcast out of it."""
        if step == "read":
            self.read_feed()
        elif step == "import_show":
            self.import_episodes()

    def read_feed(self):
        """Fetch and parse the feed, and list what is in it.

        Nothing is written and nothing is made. The user sees the podcast and
        its episodes first and chooses what to bring in: importing a back
        catalogue by accident is a slow mistake to undo.
        """
        if not self.asked:
            return
        response = requests.get(self.asked, timeout=30)
        response.raise_for_status()
        parsed = feed.parse(response.text)
        parsed["address"] = self.asked
        self.feed = parsed
        self.drawing(lambda: self.show_feed(parsed))

    def import_episodes(self):
        """Make the podcast, then write the feed into it.

        Metadata first and audio afterwards, so the podcast is there to work
        on at once and the long part can be stopped without losing it.
        """
        if self.feed is None or not self.folder:
            return
        described = self.feed["show"]
        title = described.get("title") or ""
        # A folder of its own inside the one the user chose, named after the
        # podcast: a show *is* a folder, the feed knows what it is called, and
        # somebody importing three podcasts chose where their podcasts live
        # rather than where this one goes. Making a show is the other way
        # round -- the name is typed after the folder is picked -- so it uses
        # what it was given.
        entry = self.window.library.create(
            os.path.join(self.folder, slugify(title, "podcast")), title)
        show = Show.open(entry.path)
        try:
            # This show was made here rather than opened by the window, so its
            # catalogue holds the shipped fields and nothing else yet.
            show.register_fields(self.podlibre_fields())
            show.set_fields(F.SHOW, 1,
                            dict(described, source_feed=self.feed["address"]))
            written = self.write_episodes(show, self.chosen_episodes())
            files = self.fetch_audio(show, written)
        finally:
            show.close()

        self.say(self.t("import.done", count=len(written), files=files))
        # Nothing has opened what was just made, and opening a podcast draws
        # it: the window's thread, not this one.
        self.drawing(lambda: self.window.show_requested.emit(entry.path))

    def chosen_episodes(self) -> list:
        """What the user picked, or everything if they picked nothing."""
        wanted = set(self.wanted)
        return [episode for episode in self.feed["episodes"]
                if not wanted or episode.get("guid") in wanted]

    def write_episodes(self, show, episodes) -> list:
        """The metadata, one episode at a time, stoppably.

        Gives back ``[(what the feed said, the episode made), …]`` so the
        audio can be fetched against episodes that exist.
        """
        written = []
        with self.working(self.t("activity.import_show.title"),
                          total=len(episodes)) as work:
            for number, episode in enumerate(episodes, start=1):
                if work.stopped:
                    break
                made = show.add_episode(title=episode.get("title") or "")
                show.set_fields(F.EPISODE, made.id,
                                {key: value for key, value in episode.items()
                                 if key not in feed.AUDIO})
                written.append((episode, made))
                work.step(number, episode.get("title", ""))
        return written

    def fetch_audio(self, show, written) -> int:
        """Fetch the audio one file at a time, stoppably.

        A back catalogue is gigabytes. Stopping keeps everything already
        fetched, and what is missing can be fetched again later because the URL
        is in the episode's fields.
        """
        pairs = [(episode, made) for episode, made in written
                 if episode.get("audio_url")]
        if not pairs:
            return 0

        done = 0
        with self.working(self.t("import.downloading"),
                          total=len(pairs)) as work:
            for episode, made in pairs:
                if work.stopped:
                    break
                try:
                    landed = self.fetch_one(show, episode, made, work)
                except Exception as exc:                        # noqa: BLE001
                    # One dead enclosure is ordinary: feeds outlive their
                    # hosting. The episode is imported without its audio, the
                    # URL stays in its fields, and the log says which and why
                    # -- it is the other thirty-nine that matter here.
                    self.say(f"{made.slug}: {exc}")
                    continue
                if not landed:          # Stop, caught halfway through a file
                    break
                done += 1
                work.step(done, made.title or made.slug)
        return done

    def fetch_one(self, show, episode, made, work) -> bool:
        """One enclosure, into the episode's own folder, as a clip.

        A clip and not just a file: `add_clip` is the only way audio becomes
        part of an episode, and a download that skipped it would leave the
        podcast with gigabytes on disk, an `import_audio` step reading *not
        done*, and nothing for the exporter to mix. The clip is the whole of
        what is written: `audio_file` is declared by whatever serves
        `import_audio` -- the plugin that sets a field is the one that defines
        it -- and this plugin does not serve that step.

        Measured rather than taken from the feed, which says a duration an
        episode's own file is the authority on. It is also the one check that
        the thing fetched is audio at all.

        Gives back whether the file landed: false when Stop was pressed partway
        through it, which is not a failure and not a file either.
        """
        name = feed.audio_filename(episode, made.slug)
        folder = os.path.join(show.directory, made.directory)
        os.makedirs(folder, exist_ok=True)
        destination = os.path.join(folder, name)

        response = requests.get(episode["audio_url"], timeout=120, stream=True)
        response.raise_for_status()
        with open(destination, "wb") as handle:
            for chunk in response.iter_content(chunk_size=BLOCK):
                if work.stopped:
                    # Half a file is worse than none: it would measure as
                    # audio and play as a truncated episode.
                    handle.close()
                    os.remove(destination)
                    return False
                handle.write(chunk)

        show.add_clip(made.id, os.path.join(made.directory, name),
                      duration_ms(destination))
        return True
