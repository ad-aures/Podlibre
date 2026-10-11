"""
RSS Import.

Brings a show somebody already publishes into Podlibre, from its feed.

The division of labour is the interesting part. Parsing lives in :mod:`feed`,
which knows nothing of Podlibre and is tested against saved documents with no
network and no show file. Everything here is the part that touches Podlibre:
the page, and the writing.
"""
import os

import requests
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout,
                               QWidget)

from podlibre import fields as F
from podlibre.plugin import Field, Plugin, Step

from . import feed

#: Not fields: instructions for the download.
AUDIO_FIELDS = ("audio_url", "audio_type", "audio_bytes")


class RssImportPlugin(Plugin):
    """Import a show from its RSS feed."""

    name = "RSS Import"
    identifier = "org.podlibre.rss_import"
    author = "Podlibre"
    version = "1.0.0"
    date = "2026-10-05"

    #: Where to read more about it. Shown on the Plugins screen.
    homepage = "https://codeberg.org/adaures/Podlibre"
    uses = ["network"]

    #: The id matches one Podlibre ships, so this replaces that step.
    steps = [Step("import_show", scope="application", phase="start",
                  icon="download")]

    #: Where a show came from, and a feed's own id for an episode. Shared, so a
    #: publisher can tell a show that started life elsewhere from one made
    #: here, and an exporter can keep the original ids.
    fields = [Field("source_feed", on="show", type="url"),
              Field("source_guid", on="episode", type="text")]

    # ---- the page --------------------------------------------------------
    def build(self):
        self.feed = None          # the last feed read, so Import does not
                                  # fetch and parse it again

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
        self.address.returnPressed.connect(lambda: self.start("read"))
        self.read_button = QPushButton(self.t("import.read"))
        self.read_button.clicked.connect(lambda: self.start("read"))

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
        self.import_button.clicked.connect(lambda: self.start("import_show"))
        column.addWidget(self.import_button)
        return page

    def retranslate(self):
        self.heading.setText(self.t("import.heading"))
        self.explanation.setText(self.t("import.explanation"))
        self.address_label.setText(self.t("import.feed_label"))
        self.read_button.setText(self.t("import.read"))
        self.found_label.setText(self.t("import.found"))
        self.import_button.setText(self.t("import.do_it"))

    # ---- the work --------------------------------------------------------
    def run(self, step):
        """Both halves, on a worker thread: reading a feed and writing it in."""
        if step == "read":
            self.read_feed()
        elif step == "import_show":
            self.import_episodes()

    def read_feed(self):
        """Fetch and parse the feed, and list what is in it.

        Nothing is written. The user sees the show and its episodes first and
        chooses what to bring in: importing a back catalogue by accident is a
        slow mistake to undo.
        """
        address = self.address.text().strip()
        if not address:
            return
        response = requests.get(address, timeout=30)
        response.raise_for_status()
        parsed = feed.parse(response.text)
        parsed["address"] = address
        self.feed = parsed
        self.show_feed(parsed)

    def show_feed(self, parsed):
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

    def import_episodes(self):
        """Write the feed into the open show.

        Metadata first and audio afterwards, so the library is usable at once
        and the long part can be stopped without losing it.
        """
        show = self.show
        if show is None or self.feed is None:
            return
        chosen = [item.data(Qt.ItemDataRole.UserRole)
                  for item in self.episodes.selectedItems()]
        wanted = set(chosen) if chosen else None
        episodes = [e for e in self.feed["episodes"]
                    if wanted is None or e.get("guid") in wanted]

        show.set_fields(F.SHOW, 1, dict(self.feed["show"],
                                        source_feed=self.feed["address"]))

        written = []
        with self.working(self.t("import.found"), total=len(episodes)) as work:
            for number, episode in enumerate(episodes, start=1):
                if work.stopped:
                    break
                created = show.add_episode(title=episode.get("title") or "")
                values = {("source_guid" if key == "guid" else key): value
                          for key, value in episode.items()
                          if key not in AUDIO_FIELDS}
                show.set_fields(F.EPISODE, created.id, values)
                written.append((episode, created))
                work.step(number, episode.get("title", ""))

        files = self.fetch_audio(show, written)
        self.say(self.t("import.done", count=len(written), files=files))

    def fetch_audio(self, show, written):
        """Fetch the audio one file at a time, stoppably.

        A back catalogue is gigabytes. Stopping keeps everything already
        fetched, and what is missing can be fetched again later because the URL
        is in the episode's fields.
        """
        pairs = [(e, c) for e, c in written if e.get("audio_url")]
        if not pairs:
            return 0

        done = 0
        with self.working(self.t("import.downloading"),
                          total=len(pairs)) as work:
            for episode, record in pairs:
                if work.stopped:
                    break
                name = feed.audio_filename(episode, record.slug)
                destination = os.path.join(show.directory, "episodes",
                                           record.slug)
                os.makedirs(destination, exist_ok=True)
                try:
                    response = requests.get(episode["audio_url"], timeout=120,
                                            stream=True)
                    response.raise_for_status()
                    with open(os.path.join(destination, name), "wb") as handle:
                        for chunk in response.iter_content(chunk_size=65536):
                            handle.write(chunk)
                except Exception as exc:                        # noqa: BLE001
                    # One dead enclosure is ordinary: feeds outlive their
                    # hosting. The episode is imported without its audio.
                    print(f"{record.slug}: {exc}")
                    continue
                done += 1
                work.step(done, name)
        return done
