"""
RSS Import.

Brings a podcast somebody already publishes into Podlibre, from its feed.

Parsing lives in :mod:`feed`, which knows only the field catalogue and is
tested against saved documents. Here is the part that touches Podlibre: the
page, the folder, and the writing.

What it makes is a **new** podcast: `import_show` is a step of the
application's own workflow, so there is no show to write into. Reading the
feed again later for what has been published since is not here, but the
address is kept on the show and every episode keeps its `guid`.

Two rules shape the rest. A widget may only be touched by the thread that
made it, so the address, the selection and the folder are read on the thread
that draws; and `run()` is always on a worker thread, so anything going back
to the window goes through `drawing()`.
"""
import collections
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

#: One file to fetch: where from, which folder under the show, what to call
#: it if its URL will not say, and the field to point at the copy -- or None
#: for the enclosure, which becomes a clip instead.
Fetch = collections.namedtuple(
    "Fetch", "url folder fallback target target_id key")

#: The episode fields whose value is a file rather than a place, and what to
#: call each when its URL will not say. A list and not a rule: nothing in the
#: catalogue says which URLs are files, and `link`, `podcast:funding` and
#: `itunes:new-feed-url` are pages -- fetching those would be downloading
#: somebody's website.
RESOURCES = (("image", "cover"),
             ("transcript", "transcript"),
             ("chapters_url", "chapters"))


def duration_ms(path: str) -> int:
    """How long an audio file is, in milliseconds.

    pedalboard is imported here and not at the top because the Plugins screen
    describes a plugin by importing it. Local audio has the same six lines:
    plugins do not import one another, and an audio module in Podlibre for
    two callers is more to own than six lines said twice.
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
    #: per episode needs no field: `guid` is shipped.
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

        On the thread that draws: a folder chooser is a window and the
        selection is a widget's. It is also the last point at which the user
        can change their mind, which is why it is here rather than first.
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
        # A folder of its own inside the one the user chose, named from the
        # feed: somebody importing three podcasts picked where podcasts live,
        # not where this one goes. Making a show is the other way round --
        # the name is typed after the folder -- so it uses what it was given.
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
            files = self.fetch_files(show, described, written)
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

    def wanted_files(self, described, written) -> list:
        """Everything the feed points at, as :class:`Fetch` jobs.

        Audio first: a podcast is listenable before its pictures arrive, and
        Stop is likelier to come late than early.
        """
        jobs = [Fetch(episode["audio_url"], made.directory, made.slug,
                      F.EPISODE, made.id, None)
                for episode, made in written if episode.get("audio_url")]
        if described.get("image"):
            # The show's own folder, where `show.beside` joins a stored path:
            # that is how the home page draws a cover.
            jobs.append(Fetch(described["image"], "", "cover", F.SHOW, 1,
                              "image"))
        for key, fallback in RESOURCES:
            jobs += [Fetch(episode[key], made.directory, fallback,
                           F.EPISODE, made.id, key)
                     for episode, made in written if episode.get(key)]
        return jobs

    def fetch_files(self, show, described, written) -> int:
        """Fetch the lot, one file at a time, stoppably.

        One pass rather than one per kind: a back catalogue is gigabytes, and
        Stop should mean stop whichever file it lands in. Every URL stays in
        its field until the file is there, so what is missing can be fetched
        again.
        """
        jobs = self.wanted_files(described, written)
        if not jobs:
            return 0

        done = 0
        # One session for the lot. `requests.get` opens a connection and
        # closes it again per call, so a back catalogue paid for a TLS
        # handshake per file -- and every file in one usually comes from the
        # same host.
        with self.working(self.t("import.downloading"),
                          total=len(jobs)) as work, requests.Session() as net:
            for job in jobs:
                if work.stopped:
                    break
                try:
                    landed = self.fetch_one(show, job, work, net)
                except Exception as exc:                        # noqa: BLE001
                    # One dead URL is ordinary: feeds outlive their hosting.
                    # The URL stays in its field and the log says why -- it is
                    # the other thirty-nine that matter here.
                    self.say(f"{job.url}: {exc}")
                    continue
                if not landed:          # Stop, caught halfway through a file
                    break
                done += 1
                work.step(done, os.path.basename(job.url) or job.fallback)
        return done

    def fetch_one(self, show, job, work, net) -> bool:
        """One file, into the show's folder, and what it is then known by.

        The audio becomes a **clip**, which is the only way it becomes part
        of an episode; its length is measured rather than read from the feed,
        which also checks that what arrived is audio. `audio_file` is left
        alone: it is Local audio's field to define.

        Everything else becomes the field it came from, pointed at the copy
        relative to the show folder, so a podcast that is moved keeps it.

        False when Stop was pressed partway through a file.
        """
        response = net.get(job.url, timeout=120, stream=True)
        response.raise_for_status()
        name = feed.file_name(job.url, job.fallback,
                              response.headers.get("content-type", ""),
                              default=".mp3" if job.key is None else "")
        folder = os.path.join(show.directory, job.folder)
        os.makedirs(folder, exist_ok=True)
        destination = os.path.join(folder, name)

        with open(destination, "wb") as handle:
            for chunk in response.iter_content(chunk_size=BLOCK):
                if work.stopped:
                    # Half a file is worse than none: half an episode measures
                    # as audio and plays as a recording that stops.
                    handle.close()
                    os.remove(destination)
                    return False
                handle.write(chunk)

        relative = os.path.join(job.folder, name)
        if job.key is None:
            show.add_clip(job.target_id, relative, duration_ms(destination))
        else:
            show.set_fields(job.target, job.target_id, {job.key: relative})
        return True
