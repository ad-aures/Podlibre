"""
RSS Import.

Brings a show somebody already publishes into Podlibre, from its feed.

The division of labour is the interesting part. Parsing lives in :mod:`feed`,
which knows nothing of Podlibre and is tested against saved documents with no
network and no show file. Everything here is the part that touches Podlibre:
the page, the writing, and keeping the long work off the thread that draws.

Loading rules, which are the whole registration mechanism: the class name ends
with ``Plugin``, and Podlibre instantiates it with the main window.
"""
import os
import threading

import requests
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

from . import feed

from podlibre import fields as F
from podlibre import i18n
from podlibre import workflow as W
from podlibre.loader import hookimpl
from podlibre.tasks import CANCELLED

#: This plugin's id, which is its directory name.
SOURCE = "rss_import"

#: Not fields: instructions for the download.
AUDIO_FIELDS = ("audio_url", "audio_type", "audio_bytes")


class _Worker(QObject):
    """Carries results back from a thread to the thread that draws.

    Qt signals cross threads safely, so nothing in the page needs a lock.
    """

    read = Signal(object)
    imported = Signal(object)
    failed = Signal(str)


class RssImportPlugin:
    """Import a show from its RSS feed."""

    #: Shown wherever Podlibre names this plugin. Without it the id is made
    #: readable instead, which gives "Rss import".
    name = "RSS Import"

    def __init__(self, main_window):
        self.window = main_window
        self.feed = None                 # the last feed read, so Import does
                                         # not fetch and parse it again
        self._load_catalogue()

        self.worker = _Worker()
        self.worker.read.connect(self._feed_arrived)
        self.worker.imported.connect(self._import_finished)
        self.worker.failed.connect(self._failed)

        self.dock = None
        self._build_page()

    # ---- what this plugin contributes -----------------------------------
    @hookimpl
    def podlibre_activities(self):
        """The step this plugin serves.

        Its id matches one Podlibre ships, so this *replaces* that step rather
        than appearing beside it. The strings come from this plugin's own
        catalogue: Podlibre's holds no keys for an extension it has never heard
        of.
        """
        return [W.Activity(
            "import_show", W.SCOPE_APP, "start",
            provides=(SOURCE,), icon="download",
            title=self.i18n.get("activity.import_show.title"),
            hint=self.i18n.get("activity.import_show.hint"))]

    @hookimpl
    def podlibre_fields(self):
        """Where a show came from, and a feed's own id for an episode.

        Shared, so a publisher can tell a show that started life elsewhere from
        one made here, and an exporter can keep the original ids.
        """
        return [
            F.FieldDef(key="source_feed", target=F.SHOW, type="url",
                       owner=SOURCE, shared=True),
            F.FieldDef(key="source_guid", target=F.EPISODE, type="text",
                       owner=SOURCE, shared=True),
        ]

    @hookimpl
    def podlibre_uses(self):
        """Fetching a feed and its audio is the whole of what this does."""
        return ["network"]

    @hookimpl
    def on_event(self, event_name, event_data):
        if event_name == "language_changed":
            # The language travels with the event: a plugin's catalogue is its
            # own, and Podlibre does not publish which language it is in.
            self._load_catalogue(event_data.get("language", "en"))
            self._retranslate()
        return event_data

    def _load_catalogue(self, language="en"):
        self.i18n = i18n.load(
            os.path.join(os.path.dirname(__file__), "locales"), language)

    # ---- the page --------------------------------------------------------
    def _build_page(self):
        page = QWidget()
        page.setObjectName("EditorPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column = QVBoxLayout(page)
        column.setContentsMargins(26, 22, 26, 22)
        column.setSpacing(12)

        self.heading = QLabel(self.i18n.get("import.heading"))
        self.heading.setObjectName("ScreenTitle")
        self.explanation = QLabel(self.i18n.get("import.explanation"))
        self.explanation.setObjectName("ScreenSubtitle")
        self.explanation.setWordWrap(True)
        column.addWidget(self.heading)
        column.addWidget(self.explanation)

        self.address_label = QLabel(self.i18n.get("import.feed_label"))
        self.address = QLineEdit()
        self.address.setPlaceholderText("https://example.com/feed.xml")
        self.address.returnPressed.connect(self.read_feed)
        self.read_button = QPushButton(self.i18n.get("import.read"))
        self.read_button.clicked.connect(self.read_feed)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.address, 1)
        row.addWidget(self.read_button)
        column.addWidget(self.address_label)
        column.addLayout(row)

        self.found_label = QLabel(self.i18n.get("import.found"))
        self.episodes = QListWidget()
        self.episodes.setObjectName("Card")
        self.episodes.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection)
        column.addWidget(self.found_label)
        column.addWidget(self.episodes, 1)

        self.progress = QProgressBar()
        self.progress.hide()
        column.addWidget(self.progress)

        self.import_button = QPushButton(self.i18n.get("import.do_it"))
        self.import_button.setProperty("variant", "primary")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self.import_episodes)
        column.addWidget(self.import_button)

        self.page = page

    def _retranslate(self):
        self.heading.setText(self.i18n.get("import.heading"))
        self.explanation.setText(self.i18n.get("import.explanation"))
        self.address_label.setText(self.i18n.get("import.feed_label"))
        self.read_button.setText(self.i18n.get("import.read"))
        self.found_label.setText(self.i18n.get("import.found"))
        self.import_button.setText(self.i18n.get("import.do_it"))

    # ---- reading ---------------------------------------------------------
    def read_feed(self):
        """Fetch and parse the feed, and list what is in it.

        Nothing is written. The user sees the show and its episodes first and
        chooses what to bring in: importing a back catalogue by accident is a
        slow mistake to undo.
        """
        address = self.address.text().strip()
        if not address:
            return
        self.read_button.setEnabled(False)
        self._say(self.i18n.get("import.read"))
        self._in_a_thread(self._read, address)

    def _read(self, address):
        response = requests.get(address, timeout=30)
        response.raise_for_status()
        parsed = feed.parse(response.text)
        parsed["address"] = address
        self.worker.read.emit(parsed)

    def _feed_arrived(self, parsed):
        self.feed = parsed
        self.episodes.clear()
        for episode in parsed["episodes"]:
            item = QListWidgetItem(episode.get("title") or "(untitled)")
            item.setData(Qt.ItemDataRole.UserRole, episode.get("guid"))
            detail = " · ".join(str(episode.get(key)) for key in
                                ("pub_date", "duration") if episode.get(key))
            if detail:
                item.setToolTip(detail)
            self.episodes.addItem(item)
        self.read_button.setEnabled(True)
        self.import_button.setEnabled(bool(parsed["episodes"]))
        self._say(self.i18n.get("import.found_count",
                                count=len(parsed["episodes"])))

    # ---- importing -------------------------------------------------------
    def import_episodes(self):
        """Write the feed into the open show.

        Metadata first and audio afterwards, so the library is usable at once
        and the long part can be stopped without losing it.
        """
        show = getattr(self.window, "current_show", None)
        if show is None or self.feed is None:
            return
        chosen = [item.data(Qt.ItemDataRole.UserRole)
                  for item in self.episodes.selectedItems()]
        self.import_button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self._in_a_thread(self._import, show, chosen or None)

    def _import(self, show, guids):
        wanted = set(guids) if guids else None
        chosen = [e for e in self.feed["episodes"]
                  if wanted is None or e.get("guid") in wanted]

        show.set_fields(F.SHOW, 1, dict(self.feed["show"],
                                        source_feed=self.feed["address"]))

        tasks = getattr(self.window, "tasks", None)
        task = tasks.start(self.i18n.get("import.found"), total=len(chosen),
                           owner=SOURCE) if tasks else None

        written = []
        for number, episode in enumerate(chosen, start=1):
            if task is not None and tasks.get(task.id).state == CANCELLED:
                break
            created = show.add_episode(title=episode.get("title") or "")
            values = {("source_guid" if key == "guid" else key): value
                      for key, value in episode.items()
                      if key not in AUDIO_FIELDS}
            show.set_fields(F.EPISODE, created.id, values)
            written.append((episode, created))
            if task is not None:
                tasks.progress(task.id, number, episode.get("title", ""))
        if task is not None:
            tasks.finish(task.id)

        files = self._fetch_audio(show, written)
        self.worker.imported.emit({"episodes": len(written), "files": files})

    def _fetch_audio(self, show, written):
        """Fetch the audio one file at a time, stoppably.

        A back catalogue is gigabytes. Stopping keeps everything already
        fetched, and what is missing can be fetched again later because the URL
        is in the episode's fields.
        """
        pairs = [(e, c) for e, c in written if e.get("audio_url")]
        if not pairs:
            return 0
        tasks = getattr(self.window, "tasks", None)
        task = tasks.start(self.i18n.get("import.downloading"),
                           total=len(pairs), owner=SOURCE) if tasks else None

        done = 0
        for episode, record in pairs:
            if task is not None and tasks.get(task.id).state == CANCELLED:
                break
            name = feed.audio_filename(episode, record.slug)
            destination = os.path.join(show.directory, "episodes", record.slug)
            os.makedirs(destination, exist_ok=True)
            try:
                response = requests.get(episode["audio_url"], timeout=120,
                                        stream=True)
                response.raise_for_status()
                with open(os.path.join(destination, name), "wb") as handle:
                    for chunk in response.iter_content(chunk_size=65536):
                        handle.write(chunk)
            except Exception as exc:                            # noqa: BLE001
                # One dead enclosure is ordinary: feeds outlive their hosting.
                # The episode is imported without its audio and says so.
                print(f"{record.slug}: {exc}")
                continue
            done += 1
            if task is not None:
                tasks.progress(task.id, done, name)
        if task is not None:
            tasks.finish(task.id)
        return done

    def _import_finished(self, summary):
        self.progress.hide()
        self.import_button.setEnabled(True)
        self._say(self.i18n.get("import.done", count=summary["episodes"],
                                files=summary["files"]))
        # So the shell redraws the library and the workflow with what arrived.
        self.window.emit_event("show_changed", {"source": SOURCE})

    # ---- the plumbing ----------------------------------------------------
    def _in_a_thread(self, work, *arguments):
        """Run *work* off the thread that draws, reporting a failure rather
        than letting it disappear into a thread nobody is watching."""

        def run():
            try:
                work(*arguments)
            except Exception as exc:                            # noqa: BLE001
                self.worker.failed.emit(f"{type(exc).__name__}: {exc}")

        threading.Thread(target=run, daemon=True,
                         name=f"{SOURCE}:{work.__name__}").start()

    def _failed(self, message):
        self.progress.hide()
        self.read_button.setEnabled(True)
        self.import_button.setEnabled(self.feed is not None)
        self._say(message)

    def _say(self, message):
        if hasattr(self.window, "set_status"):
            self.window.set_status(message)
