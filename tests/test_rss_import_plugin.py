"""The RSS Import plugin, loaded the way Podlibre loads it.

Not a mock of the loading: the real directory is discovered, the real module
imported, the real class found by its name and registered with pluggy. That
path is the one that breaks when a convention changes, and nothing else would
notice.

The network is replaced, because a test must not depend on somebody's feed
still being served. Everything else is real: a real library, a real show file
made by the plugin itself, real episodes, real fields.

The parser is tested on its own in test_rss_import.py.
"""
import importlib.util
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None
HAVE_AUDIO = importlib.util.find_spec("pedalboard") is not None

from PySide6.QtCore import Qt                             # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog   # noqa: E402

from podlibre import fields as F                          # noqa: E402
from podlibre import i18n                                 # noqa: E402
from podlibre import workflow as W                        # noqa: E402
from podlibre.library import Library                      # noqa: E402
from podlibre.show import Show                            # noqa: E402
from podlibre.tasks import TaskRegistry                   # noqa: E402

if HAVE_PLUGGY:
    from podlibre import loader

PLUGINS = os.path.join(ROOT, "plugins")
FEED_URL = "https://ondescourtes.fr/feed.xml"

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>Ondes Courtes</title>
    <description>L'émission qui écoute le silence.</description>
    <itunes:author>Camille Roux</itunes:author>
    <itunes:image href="https://ondescourtes.fr/cover.png"/>
    <link>https://ondescourtes.fr/</link>
    <podcast:funding url="https://ondescourtes.fr/soutenir">Soutenir</podcast:funding>
    <item>
      <title>Le son du silence</title>
      <guid>oc-014</guid>
      <itunes:duration>38:04</itunes:duration>
      <itunes:image href="https://ondescourtes.fr/14.png"/>
      <podcast:transcript url="https://ondescourtes.fr/14.vtt" type="text/vtt"/>
      <podcast:chapters url="https://ondescourtes.fr/14.json"
                        type="application/json+chapters"/>
      <enclosure url="https://ondescourtes.fr/audio/14.wav"
                 length="88244" type="audio/wav"/>
    </item>
    <item>
      <title>Micros de poche</title>
      <guid>oc-013</guid>
      <itunes:duration>41:19</itunes:duration>
    </item>
  </channel>
</rss>
"""

#: What the other end serves, by the last part of the URL asked for, with
#: the content type: a URL need not say what it points at, and then the
#: answer is the only thing that does.
SERVED = {"cover.png": (b"\x89PNG\r\n\x1a\n fake", "image/png"),
          "14.png": (b"\x89PNG\r\n\x1a\n fake", "image/png"),
          "14.vtt": (b"WEBVTT\n\n00:00.000 --> 00:02.000\nLe silence.\n",
                     "text/vtt"),
          "14.json": (b'{"version": "1.2.0", "chapters": []}',
                      "application/json+chapters")}


def a_wav(seconds: float = 0.25, rate: int = 8000) -> bytes:
    """A real WAV, so that what the plugin measures is a real duration.

    Written with the standard library rather than generated with numpy: the
    point is a file pedalboard will read, not a signal.
    """
    import io

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack("<h", 0) * int(rate * seconds))
    return buffer.getvalue()


class Answer:
    """What `requests.get` gives back, for a feed or for a file."""

    status_code = 200

    def __init__(self, text: str = "", body: bytes = b"", kind: str = ""):
        self.text = text
        self.content = text.encode("utf-8")
        self.body = body
        self.headers = {"content-type": kind} if kind else {}

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size: int = 1):
        for at in range(0, len(self.body), chunk_size):
            yield self.body[at:at + chunk_size]


class Connection:
    """A kept-open session, as much of it as the plugin uses.

    `get` goes through whatever `requests.get` is at the moment of the call,
    so a test that swaps that reaches the downloads as well as the feed.
    """

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, **kw):
        import requests
        return requests.get(url, **kw)


class Opened:
    """The window's `show_requested`, as much of it as a plugin uses."""

    def __init__(self):
        self.paths = []

    def emit(self, path):
        self.paths.append(path)


class Shell:
    """What the plugin is handed: enough of the window to be driven.

    No `when_drawing`, so `Plugin.drawing` runs the job where it stands --
    which is what a test wants and what the base class promises for a plugin
    driven by hand.
    """

    def __init__(self, library, tasks):
        #: Nothing is open: the home page is where this step is reached, and
        #: making the podcast is the plugin's job.
        self.current_show = None
        self.library = library
        self.tasks = tasks
        self.show_requested = Opened()
        self.said = []
        self.events = []
        self.language = "en"

    def set_status(self, message):
        self.said.append(message)

    def emit_event(self, name, data=None):
        self.events.append((name, data or {}))
        return data or {}


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class RssImportTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-rss-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        #: Where the user says to put it, which is a folder of podcasts
        #: rather than the podcast's own.
        self.folder = os.path.join(self.tmp, "Podcasts")
        os.makedirs(self.folder)
        self.library = Library(os.path.join(self.tmp, "library.json"))
        self.shell = Shell(self.library, TaskRegistry())

        self.manager = loader.manager()
        self.failures = []
        loaded = loader.load_all(self.manager, [PLUGINS], context=self.shell,
                                 report=self.failures.append)
        self.assertIn("rss_import", loaded, "the bundled plugin did not load")
        self.plugin, = loaded["rss_import"]

        self.requested = []
        self.audio = a_wav()
        import requests
        self.addCleanup(setattr, requests, "get", requests.get)
        self.addCleanup(setattr, requests, "Session", requests.Session)
        self.sessions = 0
        requests.get = self.fetch
        requests.Session = self.a_session

    def a_session(self):
        self.sessions += 1
        return Connection()

    def fetch(self, url, **kw):
        self.requested.append(url)
        if url.endswith(".xml"):
            return Answer(text=FEED)
        body, kind = SERVED.get(url.rsplit("/", 1)[-1],
                                (self.audio, "audio/wav"))
        return Answer(body=body, kind=kind)

    # -- driving it --------------------------------------------------------
    def read_the_feed(self):
        """Pressing Read, without the thread: the capture the button does,
        then the work the thread would do. `ask_for_the_feed` is tested on its
        own, because here it would fetch the feed a second time."""
        self.plugin.address.setText(FEED_URL)
        self.plugin.asked = FEED_URL
        self.plugin.read_feed()
        self.app.processEvents()

    def select(self, guids=()):
        for index in range(self.plugin.episodes.count()):
            item = self.plugin.episodes.item(index)
            item.setSelected(item.data(Qt.ItemDataRole.UserRole) in guids)

    @contextmanager
    def folder_chosen(self, folder=None):
        """The folder dialog, answered. It is a window, so it is never opened
        in a test -- what is being tested is what is done with the answer."""
        original = QFileDialog.getExistingDirectory
        QFileDialog.getExistingDirectory = (
            lambda *a, **kw: self.folder if folder is None else folder)
        try:
            yield
        finally:
            QFileDialog.getExistingDirectory = original

    def import_them(self, guids=()):
        """Everything pressing Import does, without the thread."""
        self.select(guids)
        with self.folder_chosen():
            self.plugin.wanted = tuple(
                item.data(Qt.ItemDataRole.UserRole)
                for item in self.plugin.episodes.selectedItems())
            self.plugin.folder = self.folder
        self.plugin.import_episodes()
        self.app.processEvents()

    def the_show(self) -> Show:
        """The podcast it made, opened again to be read."""
        path, = [entry.path for entry in self.library.all()]
        show = Show.open(path)
        self.addCleanup(show.close)
        return show

    def imported(self, guid: str = "oc-014"):
        """One episode brought in, as the show and the episode it became."""
        self.read_the_feed()
        self.import_them([guid])
        show = self.the_show()
        return show, show.episodes()[0]

    def wait_for_the_work(self, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not any(thread.name.startswith("rss_import:")
                       for thread in threading.enumerate()):
                return
            time.sleep(0.01)


class TestItLoadsTheWayPodlibreLoadsIt(RssImportTestCase):
    def test_the_class_was_found_by_its_name(self):
        self.assertEqual(type(self.plugin).__name__, "RssImportPlugin")
        self.assertTrue(self.manager.is_registered(self.plugin))

    def test_it_was_handed_the_shell(self):
        self.assertIs(self.plugin.window, self.shell)

    def test_it_declares_the_step_it_serves(self):
        self.assertEqual([a.id for a in self.plugin.podlibre_activities()],
                         ["import_show"])

    def test_the_step_replaces_the_one_podlibre_ships(self):
        """Matching a shipped id takes the step over rather than doubling it."""
        known = W.registry(self.plugin.podlibre_activities())
        self.assertEqual(known["import_show"].provides, ("rss_import",))

    def test_and_it_is_the_applications_own_step(self):
        """Not a podcast's: it is reached from the home page, where no podcast
        is open, because what it makes is the podcast."""
        step, = self.plugin.podlibre_activities()
        self.assertEqual(step.scope, W.SCOPE_APP)

    def test_the_step_is_named_from_the_plugins_own_catalogue(self):
        self.assertEqual(self.plugin.podlibre_activities()[0].title,
                         "Import from RSS")

    def test_it_declares_the_one_field_no_shipped_one_covers(self):
        """Where the podcast came from. The feed's id for an episode needs no
        field of its own -- `guid` is shipped."""
        self.assertEqual([f.key for f in self.plugin.podlibre_fields()],
                         ["source_feed"])

    def test_it_says_it_reaches_the_network(self):
        self.assertIn("network", self.plugin.podlibre_uses())

    def test_it_names_itself_rather_than_leaving_its_id_to_be_prettified(self):
        """`rss_import` made readable is "Rss import", which looks like a bug."""
        self.assertEqual(self.plugin.name, "RSS Import")


class TestReadingAFeed(RssImportTestCase):
    def test_reading_fills_the_list_and_makes_nothing(self):
        self.read_the_feed()
        self.assertEqual(self.plugin.episodes.count(), 2)
        self.assertIn("Le son du silence", self.plugin.episodes.item(0).text())
        self.assertEqual(self.library.all(), [])
        self.assertEqual(os.listdir(self.folder), [])

    def test_it_fetched_exactly_what_was_asked_for(self):
        self.read_the_feed()
        self.assertEqual(self.requested, [FEED_URL])

    def test_the_address_is_read_before_the_work_starts(self):
        """`run` is on a worker thread, and a widget may only be touched by
        the thread that made it."""
        self.plugin.address.setText("  https://example.invalid/f  ")
        self.plugin.ask_for_the_feed()
        self.assertEqual(self.plugin.asked, "https://example.invalid/f")

    def test_importing_is_refused_until_a_feed_is_read(self):
        self.assertFalse(self.plugin.import_button.isEnabled())

    def test_and_offered_once_one_is(self):
        self.read_the_feed()
        self.assertTrue(self.plugin.import_button.isEnabled())


class TestMakingThePodcast(RssImportTestCase):
    def test_it_makes_a_show_in_a_folder_of_its_own(self):
        """A show is a folder, and the feed says what the podcast is called:
        the one the user chose is where their podcasts live."""
        self.read_the_feed()
        self.import_them()
        made = os.path.join(self.folder, "ondes-courtes")
        self.assertTrue(os.path.isdir(made), os.listdir(self.folder))
        self.assertIsNotNone(Show.find_file(made))

    def test_and_puts_it_in_the_library(self):
        self.read_the_feed()
        self.import_them()
        self.assertEqual([entry.name for entry in self.library.all()],
                         ["Ondes Courtes"])

    def test_the_episodes_reach_the_database(self):
        self.read_the_feed()
        self.import_them()
        self.assertEqual([e.title for e in self.the_show().episodes()],
                         ["Le son du silence", "Micros de poche"])

    def test_and_so_does_what_the_channel_said(self):
        self.read_the_feed()
        self.import_them()
        show = self.the_show()
        self.assertEqual(show.show_field("title"), "Ondes Courtes")
        self.assertEqual(show.show_field("author"), "Camille Roux")

    def test_where_the_podcast_came_from_is_recorded(self):
        """The plugin's own field, registered on a show it made itself: the
        window was not the one that opened it."""
        self.read_the_feed()
        self.import_them()
        self.assertEqual(self.the_show().show_field("source_feed"), FEED_URL)

    def test_the_feeds_own_id_is_kept(self):
        self.read_the_feed()
        self.import_them()
        show = self.the_show()
        first = show.episodes()[0]
        self.assertEqual(show.field(F.EPISODE, first.id, "guid"), "oc-014")

    def test_only_the_chosen_episodes_are_imported(self):
        self.read_the_feed()
        self.import_them(["oc-013"])
        self.assertEqual([e.title for e in self.the_show().episodes()],
                         ["Micros de poche"])

    def test_the_window_is_told_to_open_what_was_made(self):
        """Nothing else would: the library has a new row and the user is
        standing on the home page."""
        self.read_the_feed()
        self.import_them()
        self.assertEqual(self.shell.show_requested.paths,
                         [entry.path for entry in self.library.all()])

    def test_a_task_is_registered_so_it_can_be_watched(self):
        self.read_the_feed()
        self.import_them()
        tasks = self.shell.tasks.all()
        self.assertTrue(tasks, "importing should register a task")
        self.assertTrue(all(task.owner == "rss_import" for task in tasks))

    def test_it_says_what_it_did(self):
        self.read_the_feed()
        self.import_them()
        self.assertTrue(any(said.startswith("Imported 2 episodes")
                            for said in self.shell.said), self.shell.said)

    def test_nothing_happens_without_a_feed_or_a_folder(self):
        self.plugin.import_episodes()              # must not raise
        self.assertEqual(self.library.all(), [])


class TestWhatThePressReadsBeforeItStarts(RssImportTestCase):
    """Both are widgets' and `run` is on a worker thread, so both are read on
    the thread that draws and handed over."""

    def setUp(self):
        super().setUp()
        self.started = []
        self.plugin.start = self.started.append

    def test_the_selection_and_the_folder(self):
        self.read_the_feed()
        self.select(["oc-013"])
        with self.folder_chosen():
            self.plugin.ask_where_to_put_it()
        self.assertEqual(self.started, ["import_show"])
        self.assertEqual(self.plugin.wanted, ("oc-013",))
        self.assertEqual(self.plugin.folder, self.folder)

    def test_and_a_cancelled_dialog_starts_nothing(self):
        self.read_the_feed()
        with self.folder_chosen(folder=""):
            self.plugin.ask_where_to_put_it()
        self.assertEqual(self.started, [])

    def test_as_does_pressing_it_before_a_feed_is_read(self):
        with self.folder_chosen():
            self.plugin.ask_where_to_put_it()
        self.assertEqual(self.started, [])


class TestTheLanguage(RssImportTestCase):
    def test_its_strings_follow_the_application(self):
        self.plugin.on_event("language_changed", {"language": "fr"})
        self.assertEqual(self.plugin.read_button.text(), "Lire le flux")

    def test_and_so_does_the_step_it_declares(self):
        self.plugin.on_event("language_changed", {"language": "fr"})
        self.assertEqual(self.plugin.podlibre_activities()[0].title,
                         "Importer depuis RSS")

    def test_an_event_it_does_not_know_is_ignored(self):
        before = self.plugin.read_button.text()
        self.plugin.on_event("something_else", {})
        self.assertEqual(self.plugin.read_button.text(), before)


class TestWhenThingsGoWrong(RssImportTestCase):
    def test_a_feed_that_will_not_load_is_reported_not_swallowed(self):
        import requests

        def angry(url, **kw):
            raise requests.RequestException("no route to host")

        requests.get = angry
        self.plugin.address.setText("https://nowhere.invalid/f")
        self.plugin.ask_for_the_feed()
        self.plugin.start("read")
        self.wait_for_the_work()
        self.assertTrue(any("no route to host" in said
                            for said in self.shell.said), self.shell.said)

    def test_a_folder_that_already_holds_a_podcast_is_not_written_over(self):
        """Importing the same feed twice is the way to meet this."""
        self.read_the_feed()
        self.import_them()
        self.plugin.folder = self.folder
        with self.assertRaises(Exception):
            self.plugin.import_episodes()
        self.assertEqual(len(self.library.all()), 1)


class TestTheFilesAFeedPointsAt(RssImportTestCase):
    """A podcast with its own copy of its cover, transcripts and chapters
    still has them when the host it came from is gone -- and a cover that is
    a URL cannot be drawn on the home page, which reads a stored path.

    No pedalboard here: nothing in this class measures audio.
    """

    def test_the_shows_cover_lands_in_the_shows_own_folder(self):
        show, _episode = self.imported()
        self.assertEqual(show.show_field("image"), "cover.png")
        self.assertTrue(os.path.isfile(
            os.path.join(show.directory, "cover.png")))

    def test_and_an_episodes_cover_in_the_episodes(self):
        show, episode = self.imported()
        where = os.path.join(episode.directory, "14.png")
        self.assertEqual(show.field(F.EPISODE, episode.id, "image"), where)
        self.assertTrue(os.path.isfile(os.path.join(show.directory, where)))

    def test_and_its_transcript_and_its_chapters(self):
        show, episode = self.imported()
        for key, name in (("transcript", "14.vtt"),
                          ("chapters_url", "14.json")):
            with self.subTest(key):
                where = os.path.join(episode.directory, name)
                self.assertEqual(show.field(F.EPISODE, episode.id, key), where)
                self.assertTrue(
                    os.path.isfile(os.path.join(show.directory, where)))

    def test_what_is_kept_is_the_copy_and_not_the_url(self):
        """The point: nothing but the next read of the feed needs their
        server any more."""
        show, episode = self.imported()
        for target, target_id, key in ((F.SHOW, 1, "image"),
                                       (F.EPISODE, episode.id, "image"),
                                       (F.EPISODE, episode.id, "transcript"),
                                       (F.EPISODE, episode.id, "chapters_url")):
            with self.subTest(key, target=target):
                self.assertNotIn("://", show.field(target, target_id, key))

    def test_a_url_that_is_a_place_rather_than_a_file_is_left_alone(self):
        """`link` is a website and `podcast:funding` is a page to go and
        donate on. Fetching those would be downloading somebody's site."""
        show, _episode = self.imported()
        self.assertEqual(show.show_field("link"), "https://ondescourtes.fr/")
        self.assertEqual(show.show_field("funding"),
                         "https://ondescourtes.fr/soutenir")
        for url in self.requested:
            self.assertNotIn("soutenir", url)
        self.assertNotIn("https://ondescourtes.fr/", self.requested)

    def test_the_count_it_reports_is_every_file(self):
        """Five: the audio, the show's cover, the episode's cover, its
        transcript and its chapters."""
        self.read_the_feed()
        self.import_them(["oc-014"])
        self.assertTrue(any("and 5 files" in said for said in self.shell.said),
                        self.shell.said)

    def test_one_connection_serves_every_file(self):
        """`requests.get` opens one and closes it again per call, which on a
        back catalogue is a TLS handshake per file."""
        self.imported()
        self.assertEqual(self.sessions, 1)
        self.assertGreater(len(self.requested), 2)

    def test_an_episode_the_feed_says_nothing_about_gets_nothing(self):
        show, episode = self.imported("oc-013")
        self.assertIsNone(show.field(F.EPISODE, episode.id, "transcript"))
        self.assertEqual(os.listdir(
            os.path.join(show.directory, episode.directory)), [])


@unittest.skipUnless(HAVE_PLUGGY and HAVE_AUDIO,
                     "pluggy or pedalboard is not installed")
class TestTheAudio(RssImportTestCase):
    """The enclosure, which is the half that takes the time.

    A clip and not merely a file: `add_clip` is the only way audio becomes
    part of an episode, and a download that skipped it would leave a podcast
    with gigabytes on disk and an `import_audio` step reading *not done*.
    """

    def test_the_file_lands_in_the_episodes_own_folder(self):
        show, episode = self.imported()
        self.assertTrue(os.path.isfile(
            os.path.join(show.directory, episode.directory, "14.wav")))

    def test_and_is_registered_as_a_clip_with_a_measured_length(self):
        show, episode = self.imported()
        clip, = show.clips(episode.id)
        self.assertEqual(clip.duration_ms, 250)
        self.assertEqual(clip.source,
                         os.path.join(episode.directory, "14.wav"))

    def test_and_no_field_another_plugin_owns_is_written(self):
        """`audio_file` is declared by whatever serves `import_audio`, which
        is not this plugin. The clip is the record that counts -- the step
        reads done from the clips, not from that field."""
        show, episode = self.imported()
        self.assertIsNone(show.catalogue.get(F.EPISODE, "audio_file"))
        self.assertTrue(show.clips(episode.id))

    def test_an_episode_with_no_enclosure_is_imported_without_one(self):
        self.read_the_feed()
        self.import_them(["oc-013"])
        show = self.the_show()
        self.assertEqual(show.clips(show.episodes()[0].id), [])

    def test_a_dead_enclosure_costs_its_own_episode_and_no_other(self):
        """Feeds outlive their hosting."""
        import requests

        def half_dead(url, **kw):
            self.requested.append(url)
            if url.endswith(".xml"):
                return Answer(text=FEED)
            raise requests.RequestException("410 Gone")

        self.read_the_feed()
        requests.get = half_dead
        self.import_them()
        show = self.the_show()
        self.assertEqual([e.title for e in show.episodes()],
                         ["Le son du silence", "Micros de poche"])
        self.assertTrue(any("410 Gone" in said for said in self.shell.said),
                        self.shell.said)


@unittest.skipUnless(HAVE_AUDIO, "pedalboard is not installed")
class TestFinishingAnImportThatStopped(RssImportTestCase):
    """A back catalogue is gigabytes, so an import that stops partway is
    ordinary rather than exceptional.

    What it did not finish is finished from the same page: reading the feed
    again would make a second podcast, and the one on disk would keep its
    episodes and never get their audio. This is the half that was missing --
    a real import left 77 episodes with four recordings between them and no
    way at all to ask for the rest.
    """

    def setUp(self):
        super().setUp()
        #: URLs the other end has stopped serving, which is how an import is
        #: made to stop where a real one did.
        self.dead = set()

    def fetch(self, url, **kw):
        if url in self.dead:
            raise OSError("the connection went away")
        return super().fetch(url, **kw)

    def a_stopped_import(self):
        """One episode imported with its audio never arriving."""
        self.dead = {"https://ondescourtes.fr/audio/14.wav"}
        show, episode = self.imported()
        self.dead = set()
        self.requested.clear()
        self.shell.current_show = show
        return show, episode

    def test_the_episode_is_there_and_its_audio_is_not(self):
        """The state this exists to put right, and the state the user sees:
        the page reads the show file, so an episode with no clip says it has
        no audio however many bytes are in its folder."""
        show, episode = self.a_stopped_import()
        self.assertEqual(show.episodes()[0].title, "Le son du silence")
        self.assertEqual(show.clips(episode.id), [])

    def test_and_fetching_what_is_missing_brings_it_in(self):
        show, episode = self.a_stopped_import()
        self.plugin.fetch_missing()
        clip, = show.clips(episode.id)
        self.assertEqual(clip.duration_ms, 250)
        self.assertEqual(clip.source,
                         os.path.join(episode.directory, "14.wav"))

    def test_and_the_feed_is_read_again_to_find_the_enclosure(self):
        """An enclosure is not a field: what it pointed at is either a clip
        on the episode or nothing, so the address is only in the feed."""
        self.a_stopped_import()
        self.plugin.fetch_missing()
        self.assertIn(FEED_URL, self.requested)

    def test_and_what_is_already_there_is_not_fetched_twice(self):
        show, episode = self.imported()
        self.shell.current_show = show
        self.requested.clear()
        self.plugin.fetch_missing()
        self.assertNotIn("https://ondescourtes.fr/audio/14.wav",
                         self.requested)
        self.assertEqual(len(show.clips(episode.id)), 1)

    def test_and_a_file_that_never_arrived_is_asked_of_its_own_field(self):
        """Every other URL stays in its field until the copy is there, so
        the podcast knows what is missing without being told."""
        show, episode = self.a_stopped_import()
        show.set_field(F.EPISODE, episode.id, "transcript",
                       "https://ondescourtes.fr/14.vtt")
        self.plugin.fetch_missing()
        self.assertEqual(show.field(F.EPISODE, episode.id, "transcript"),
                         os.path.join(episode.directory, "14.vtt"))

    def test_but_an_episode_published_since_is_not_brought_in(self):
        """Finishing a download is not refreshing a feed. The feed holds two
        episodes and one was imported; the other stays where it is."""
        show, _episode = self.a_stopped_import()
        self.plugin.fetch_missing()
        self.assertEqual([one.title for one in show.episodes()],
                         ["Le son du silence"])

    def test_a_podcast_that_came_from_no_feed_is_left_alone(self):
        made = Show.create(os.path.join(self.tmp, "By hand"), "By hand")
        self.addCleanup(made.close)
        # What the window does for every show it opens, so a plugin's own
        # field is in the catalogue whether or not that plugin made it.
        made.register_fields(self.plugin.podlibre_fields())
        self.shell.current_show = made
        self.plugin.fetch_missing()
        self.assertEqual(self.requested, [])
        self.assertFalse(self.plugin.fetch_button.isVisible())

    def test_and_a_show_that_never_heard_of_this_plugin_does_not_break_it(self):
        """The shell registers a plugin's fields when it opens a podcast,
        and a plugin's page is built while one is already open -- so asking
        that show for this plugin's own field is asking for a field its
        catalogue has not got. The catalogue is asked first, not the show."""
        made = Show.create(os.path.join(self.tmp, "Older"), "Older")
        self.addCleanup(made.close)
        self.shell.current_show = made
        self.plugin.show_changed()
        self.assertFalse(self.plugin.fetch_button.isVisible())
        self.plugin.fetch_missing()
        self.assertEqual(self.requested, [])

    def test_the_page_says_how_many_episodes_have_no_audio(self):
        show, _episode = self.a_stopped_import()
        self.plugin.show_changed()
        self.assertEqual(
            self.plugin.missing.text(),
            self.plugin.t("import.missing", show=show.title, count=1))

    def test_and_says_so_when_every_episode_has_its_own(self):
        show, _episode = self.imported()
        self.shell.current_show = show
        self.plugin.show_changed()
        self.assertEqual(self.plugin.missing.text(),
                         self.plugin.t("import.missing_none",
                                       show=show.title))


NAMELESS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>Café Radio</title>
    <itunes:image href="https://cafe.example/art/cafe-radio.podlibre"/>
    <item>
      <title>Three</title>
      <podcast:transcript url="https://cafe.example/transcripts/3.json"
                          type="application/json"/>
      <podcast:chapters url="https://cafe.example/chapters/3.json"
                        type="application/json+chapters"/>
    </item>
    <item><title>Two</title></item>
    <item><title>One</title></item>
  </channel>
</rss>
"""


class TestAFeedThatIsLessTidy(RssImportTestCase):
    """No ids, names that collide, and a server that will not say what
    alphabet it is writing in."""

    def fetch(self, url, **kw):
        self.requested.append(url)
        if url.endswith(".xml"):
            answer = Answer(text=NAMELESS)
            # What `requests` makes of `text/xml` with no charset.
            answer.text = NAMELESS.encode("utf-8").decode("iso-8859-1")
            return answer
        name = url.rsplit("/", 2)
        return Answer(body="/".join(name[-2:]).encode(), kind="text/plain")

    def bring_in(self, titles=()):
        self.read_the_feed()
        for index in range(self.plugin.episodes.count()):
            item = self.plugin.episodes.item(index)
            item.setSelected(item.text() in titles)
        with self.folder_chosen():
            self.plugin.ask_where_to_put_it()
        self.plugin.import_episodes()
        self.app.processEvents()
        return self.the_show()

    def setUp(self):
        super().setUp()
        self.plugin.start = lambda step: None

    def test_the_bytes_decide_what_alphabet_it_is_in(self):
        self.assertEqual(self.bring_in().title, "Café Radio")

    def test_one_episode_chosen_is_one_episode_made(self):
        """With no ids to tell them apart, choosing one chose them all."""
        show = self.bring_in(["Two"])
        self.assertEqual([made.title for made in show.episodes()], ["Two"])

    def test_two_files_of_one_name_are_both_kept(self):
        show = self.bring_in(["Three"])
        episode, = show.episodes()
        kept = {key: show.field(F.EPISODE, episode.id, key)
                for key in ("transcript", "chapters_url")}
        self.assertNotEqual(kept["transcript"], kept["chapters_url"])
        for key, said in (("transcript", b"transcripts/3.json"),
                          ("chapters_url", b"chapters/3.json")):
            with open(os.path.join(show.directory, kept[key]), "rb") as handle:
                self.assertEqual(handle.read(), said, key)

    def test_a_file_is_never_given_a_show_files_name(self):
        """The cover goes in the show's own folder, beside the database: a
        feed naming it `cafe-radio.podlibre` wrote over the podcast."""
        show = self.bring_in(["Three"])
        self.assertFalse(show.show_field("image").endswith(".podlibre"))
        self.assertEqual(
            [name for name in os.listdir(show.directory)
             if name.endswith(".podlibre")], ["cafe-radio.podlibre"])


if __name__ == "__main__":
    unittest.main()


DATED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Hourly</title>
    <item><title>Newest</title><guid>h-3</guid>
      <pubDate>Wed, 03 Jun 2026 08:00:00 +0000</pubDate></item>
    <item><title>Middle</title><guid>h-2</guid>
      <pubDate>Tue, 02 Jun 2026 08:00:00 +0000</pubDate></item>
    <item><title>Oldest</title><guid>h-1</guid>
      <pubDate>Mon, 01 Jun 2026 08:00:00 +0000</pubDate></item>
  </channel>
</rss>
"""


class TestAFeedThatSaysWhen(RssImportTestCase):
    """A feed lists its newest episode first and a show keeps its newest
    last: brought in as listed, the home page called the oldest episode
    the latest."""

    def fetch(self, url, **kw):
        self.requested.append(url)
        return Answer(text=DATED)

    def test_the_episodes_are_made_oldest_first(self):
        self.read_the_feed()
        self.import_them()
        self.assertEqual([e.title for e in self.the_show().episodes()],
                         ["Oldest", "Middle", "Newest"])

    def test_so_the_latest_is_the_newest(self):
        self.read_the_feed()
        self.import_them()
        self.assertEqual(Show.glance(self.the_show().directory).latest,
                         "Newest")

