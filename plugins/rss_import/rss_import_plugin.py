"""
RSS Import.

Brings a podcast somebody already publishes into Podlibre, from its feed.

Parsing lives in :mod:`feed`, which knows only the field catalogue and is
tested against saved documents. Here is the part that touches Podlibre: the
page, the folder, and the writing.

What it makes is a **new** podcast: `import_show` is a step of the
application's own workflow, so there is no show to write into. Reading the
feed again later for what has been published since is not here; what is
here is finishing an import that stopped, because a back catalogue is
gigabytes and stopping one is ordinary. The address is kept on the show and
every episode keeps its `guid`, which is what the two have in common.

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
from podlibre.show import SUFFIX, Show, slugify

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


def is_an_address(value) -> bool:
    """Whether a field still holds a URL rather than a file beside the show.

    Every URL stays in its field until the copy is there, so one that is
    still an address is one that never arrived.
    """
    return bool(value) and str(value).startswith(("http://", "https://"))


def identity(episode: dict, index: int) -> str:
    """What an episode in a feed is chosen by: its id, or its place.

    The place for a feed that gives no ids, where choosing one episode
    would otherwise choose every episode that has none.
    """
    return episode.get("guid") or f"#{index}"


def a_free_name(name: str, fallback: str, taken) -> str:
    """*name*, or one near it that is not among *taken*.

    The feed chooses the name, so it is not trusted with one that means
    something here: a show file's, or an export's, which is what gets
    published. Two files of one name -- `transcripts/12.json` and
    `chapters/12.json` -- would be one file otherwise.
    """
    if name.lower().endswith(SUFFIX):
        name = fallback
    elif name.startswith("export."):
        name = f"{fallback}-{name}"
    stem, extension = os.path.splitext(name)
    free, n = name, 2
    while free in taken:
        free, n = f"{stem}-{n}{extension}", n + 1
    return free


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

        # The podcast already open, when it came from a feed. What an import
        # did not finish is finished from here: reading the feed again would
        # make a second podcast rather than fill in this one.
        self.missing = QLabel("")
        self.missing.setObjectName("ScreenSubtitle")
        self.missing.setWordWrap(True)
        self.fetch_button = QPushButton(self.t("import.fetch_missing"))
        self.fetch_button.clicked.connect(self.ask_for_what_is_missing)
        self.mark(self.fetch_button, "download")
        unfinished = QHBoxLayout()
        unfinished.setSpacing(8)
        unfinished.addWidget(self.missing, 1)
        unfinished.addWidget(self.fetch_button)
        column.addLayout(unfinished)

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
        self._say_what_is_missing()
        return page

    def retranslate(self):
        self.heading.setText(self.t("import.heading"))
        self.explanation.setText(self.t("import.explanation"))
        self.address_label.setText(self.t("import.feed_label"))
        self.read_button.setText(self.t("import.read"))
        self.found_label.setText(self.t("import.found"))
        self.import_button.setText(self.t("import.do_it"))
        self.fetch_button.setText(self.t("import.fetch_missing"))
        self._say_what_is_missing()

    def show_changed(self):
        """A podcast was opened or written to: say again what it is short of."""
        self._say_what_is_missing()

    def came_from_a_feed(self, show) -> str:
        """Where the open podcast came from, or nothing.

        Asked of the catalogue before the show: this plugin's own field is
        registered on a show when the shell opens it, and a page is built
        before that has happened for the show already open.
        """
        if show is None or show.catalogue.get(F.SHOW, "source_feed") is None:
            return ""
        return show.field(F.SHOW, 1, "source_feed") or ""

    def _say_what_is_missing(self) -> None:
        """What an import left behind, on the podcast that is open.

        Hidden for a podcast that did not come from a feed, which is most of
        them: there is nothing to finish and nothing to say. The count is of
        episodes with no audio, which is the one thing countable without
        reading the feed again.
        """
        show = self.show
        address = self.came_from_a_feed(show)
        for one in (self.missing, self.fetch_button):
            one.setVisible(bool(address))
        if not address:
            return
        # Named, because this page is reached from the home page and the
        # podcast it is about is whichever one is open rather than anything
        # on screen here.
        silent = sum(1 for made in show.episodes() if not show.clips(made.id))
        self.missing.setText(
            self.t("import.missing", show=show.title, count=silent) if silent
            else self.t("import.missing_none", show=show.title))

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

    def ask_for_what_is_missing(self) -> None:
        """Finish the import of the podcast that is open."""
        if self.show is not None:
            self.start("fetch_missing")

    def show_feed(self, parsed) -> None:
        """List what the feed holds, so the user can choose from it."""
        self.episodes.clear()
        for index, episode in enumerate(parsed["episodes"]):
            item = QListWidgetItem(episode.get("title") or "(untitled)")
            item.setData(Qt.ItemDataRole.UserRole, identity(episode, index))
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
        elif step == "fetch_missing":
            self.fetch_missing()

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
        # The bytes, so the document's own declaration says what alphabet
        # it is in: `text/xml` with no charset is read as Latin-1.
        parsed = feed.parse(response.content)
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
        chosen = [episode for index, episode in enumerate(self.feed["episodes"])
                  if not wanted or identity(episode, index) in wanted]
        # A show keeps its newest episode last and a feed lists it first.
        # Only where every episode is dated: without dates the feed's own
        # order is all there is to go on.
        if all(episode.get("pub_date") for episode in chosen):
            chosen.sort(key=lambda episode: episode["pub_date"])
        return chosen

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
        """Everything a fresh import points at."""
        return self.fetch_all(show, self.wanted_files(described, written))

    def missing_files(self, show, parsed) -> list:
        """The jobs an import left behind: what the feed names and the
        podcast has not got.

        Episodes are matched on the feed's own id, which every imported one
        keeps, so renaming one here does not lose its place. Nothing new is
        made: an episode published since the import is not brought in,
        because that is refreshing a feed and this is finishing a download.

        The audio is asked of the feed and everything else of the podcast.
        An enclosure is not a field -- it is instructions for a download,
        and what it pointed at is either a clip on the episode or nothing --
        while every other URL stayed in its own field until the copy
        arrived.
        """
        said = {episode["guid"]: episode for episode in parsed["episodes"]
                if episode.get("guid")}
        jobs = []
        for made in show.episodes():
            episode = said.get(show.field(F.EPISODE, made.id, "guid"))
            if episode is None:
                continue
            if episode.get("audio_url") and not show.clips(made.id):
                jobs.append(Fetch(episode["audio_url"], made.directory,
                                  made.slug, F.EPISODE, made.id, None))
            jobs += [Fetch(show.field(F.EPISODE, made.id, key),
                           made.directory, fallback, F.EPISODE, made.id, key)
                     for key, fallback in RESOURCES
                     if is_an_address(show.field(F.EPISODE, made.id, key))]
        cover = show.field(F.SHOW, 1, "image")
        if is_an_address(cover):
            jobs.append(Fetch(cover, "", "cover", F.SHOW, 1, "image"))
        return jobs

    def fetch_missing(self) -> None:
        """Finish an import that stopped, on the podcast that is open.

        The feed is read again rather than remembered: it is where the
        enclosures live, and a podcast imported before this existed has
        nothing else to go on.
        """
        show = self.show
        address = self.came_from_a_feed(show)
        if not address:
            return
        response = requests.get(address, timeout=30)
        response.raise_for_status()
        jobs = self.missing_files(show, feed.parse(response.content))
        files = self.fetch_all(show, jobs)
        self.say(self.t("import.fetched", count=files) if jobs
                 else self.t("import.nothing_to_fetch"))
        self.drawing(self._say_what_is_missing)

    def fetch_all(self, show, jobs) -> int:
        """Fetch the lot, one file at a time, stoppably.

        One pass rather than one per kind: a back catalogue is gigabytes, and
        Stop should mean stop whichever file it lands in. Every URL stays in
        its field until the file is there, so what is missing can be fetched
        again.
        """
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

    def names_in_use(self, show, job) -> set:
        """The files beside this one that the podcast already points at."""
        said = [show.field(job.target, job.target_id, key)
                for key in (("image",) if job.target == F.SHOW
                            else [key for key, _fallback in RESOURCES])]
        if job.target == F.EPISODE:
            said += [clip.source for clip in show.clips(job.target_id)]
        return {os.path.basename(value) for value in said
                if value and not is_an_address(value)}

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
        name = a_free_name(name, job.fallback, self.names_in_use(show, job))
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

        # Stored, so spelled the way every system reads it.
        relative = f"{job.folder}/{name}" if job.folder else name
        if job.key is None:
            show.add_clip(job.target_id, relative, duration_ms(destination))
        else:
            show.set_fields(job.target, job.target_id, {job.key: relative})
        return True
