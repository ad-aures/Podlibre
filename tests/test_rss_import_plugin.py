"""The bundled plugin, loaded the way Podlibre loads it.

Not a mock of the loading: the real directory is discovered, the real module
imported, the real class found by its name and registered with pluggy. That
path is the one that breaks when a convention changes, and nothing else would
notice.

The network is replaced, because a test must not depend on somebody's feed
still being served. Everything else is real: a real show file, real episodes,
real fields.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None

from PySide6.QtWidgets import QApplication                  # noqa: E402

from podlibre import fields as F                            # noqa: E402
from podlibre import i18n                                   # noqa: E402
from podlibre import workflow as W                          # noqa: E402
from podlibre.show import Show                              # noqa: E402
from podlibre.tasks import TaskRegistry                     # noqa: E402

if HAVE_PLUGGY:
    from podlibre import loader

PLUGINS = os.path.join(ROOT, "plugins")

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>Ondes Courtes</title>
    <description>L'émission qui écoute le silence.</description>
    <itunes:author>Camille Roux</itunes:author>
    <item>
      <title>Le son du silence</title>
      <guid>oc-014</guid>
      <itunes:duration>38:04</itunes:duration>
    </item>
    <item>
      <title>Micros de poche</title>
      <guid>oc-013</guid>
      <itunes:duration>41:19</itunes:duration>
    </item>
  </channel>
</rss>
"""


class Answer:
    status_code = 200
    text = FEED

    def raise_for_status(self):
        pass


class Shell:
    """What the plugin is handed: enough of the window to be driven."""

    def __init__(self, show, tasks):
        self.current_show = show
        self.tasks = tasks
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
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "")
        self.addCleanup(self.show.close)
        self.shell = Shell(self.show, TaskRegistry())

        self.manager = loader.manager()
        # The old out-of-process plugin.py is still in this directory and does
        # not import as part of a package. It is reported and skipped, which is
        # the behaviour being relied on here, and it goes away with the rest of
        # that framework.
        self.failures = []
        loaded = loader.load_all(self.manager, [PLUGINS], context=self.shell,
                                 report=self.failures.append)
        self.assertIn("rss_import", loaded, "the bundled plugin did not load")
        self.plugin, = loaded["rss_import"]

        # The fields it declares, registered as the launcher would.
        for result in self.manager.hook.podlibre_fields():
            self.show.register_fields(result)

        self.requested = []
        import requests
        original = requests.get
        self.addCleanup(setattr, requests, "get", original)
        requests.get = self.fetch

    def fetch(self, url, **kw):
        self.requested.append(url)
        return Answer()

    def read_the_feed(self):
        self.plugin.address.setText("https://ondescourtes.fr/feed.xml")
        self.plugin._read("https://ondescourtes.fr/feed.xml")
        self.app.processEvents()


class TestItLoadsTheWayPodlibreLoadsIt(RssImportTestCase):
    def test_the_class_was_found_by_its_name(self):
        self.assertEqual(type(self.plugin).__name__, "RssImportPlugin")
        self.assertTrue(self.manager.is_registered(self.plugin))

    def test_it_was_handed_the_shell(self):
        self.assertIs(self.plugin.window, self.shell)

    def test_it_declares_the_step_it_serves(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        self.assertEqual([a.id for a in declared], ["import_show"])

    def test_the_step_replaces_the_one_podlibre_ships(self):
        """Matching a shipped id takes the step over rather than doubling it."""
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        known = W.registry(declared)
        self.assertEqual(known["import_show"].provides, ("rss_import",))

    def test_the_step_is_named_from_the_plugins_own_catalogue(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result][0]
        self.assertEqual(declared.title, "Import from RSS")

    def test_it_declares_its_fields(self):
        declared = [f.key for result in self.manager.hook.podlibre_fields()
                    for f in result]
        self.assertEqual(sorted(declared), ["source_feed", "source_guid"])

    def test_and_the_show_takes_them(self):
        self.show.set_field(F.SHOW, 1, "source_feed", "https://example.invalid/f")
        self.assertEqual(self.show.show_field("source_feed"),
                         "https://example.invalid/f")

    def test_it_names_itself_rather_than_leaving_its_id_to_be_prettified(self):
        """`rss_import` made readable is "Rss import", which looks like a bug."""
        self.assertEqual(self.plugin.name, "RSS Import")


class TestReadingAFeed(RssImportTestCase):
    def test_reading_fills_the_list_and_writes_nothing(self):
        self.read_the_feed()
        self.assertEqual(self.plugin.episodes.count(), 2)
        self.assertIn("Le son du silence", self.plugin.episodes.item(0).text())
        self.assertEqual(self.show.episodes(), [])

    def test_it_fetched_exactly_what_was_asked_for(self):
        self.read_the_feed()
        self.assertEqual(self.requested, ["https://ondescourtes.fr/feed.xml"])

    def test_importing_is_refused_until_a_feed_is_read(self):
        self.assertFalse(self.plugin.import_button.isEnabled())

    def test_and_offered_once_one_is(self):
        self.read_the_feed()
        self.assertTrue(self.plugin.import_button.isEnabled())


class TestImporting(RssImportTestCase):
    def test_it_reaches_the_database(self):
        self.read_the_feed()
        self.plugin._import(self.show, None)
        self.app.processEvents()

        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Le son du silence", "Micros de poche"])
        self.assertEqual(self.show.show_field("author"), "Camille Roux")

    def test_the_feeds_own_id_is_kept(self):
        self.read_the_feed()
        self.plugin._import(self.show, None)
        first = self.show.episodes()[0]
        self.assertEqual(self.show.field(F.EPISODE, first.id, "source_guid"),
                         "oc-014")

    def test_where_the_show_came_from_is_recorded(self):
        self.read_the_feed()
        self.plugin._import(self.show, None)
        self.assertEqual(self.show.show_field("source_feed"),
                         "https://ondescourtes.fr/feed.xml")

    def test_only_the_chosen_episodes_are_imported(self):
        self.read_the_feed()
        self.plugin._import(self.show, ["oc-013"])
        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Micros de poche"])

    def test_a_task_is_registered_so_it_can_be_watched(self):
        self.read_the_feed()
        self.plugin._import(self.show, None)
        titles = [t.title for t in self.shell.tasks.all()]
        self.assertTrue(titles, "importing should register a task")
        self.assertTrue(all(t.owner == "rss_import"
                            for t in self.shell.tasks.all()))

    def test_it_says_so_when_the_work_is_done(self):
        self.read_the_feed()
        self.plugin._import(self.show, None)
        self.plugin._import_finished({"episodes": 2, "files": 0})
        self.assertIn("Imported 2 episodes and 0 audio files.", self.shell.said)

    def test_and_tells_the_other_plugins(self):
        """Nothing imports anything else; they hear it on the bus."""
        self.plugin._import_finished({"episodes": 2, "files": 0})
        self.assertIn("show_changed", [name for name, _ in self.shell.events])


class TestTheLanguage(RssImportTestCase):
    def test_its_strings_follow_the_application(self):
        self.plugin.on_event("language_changed", {"language": "fr"})
        self.assertEqual(self.plugin.read_button.text(), "Lire le flux")

    def test_and_so_does_the_step_it_declares(self):
        self.plugin.on_event("language_changed", {"language": "fr"})
        declared = self.plugin.podlibre_activities()[0]
        self.assertEqual(declared.title, "Importer depuis RSS")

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
        self.plugin._in_a_thread(self.plugin._read, "https://nowhere.invalid/f")
        for _ in range(200):
            self.app.processEvents()
            if self.shell.said:
                break
        self.assertTrue(any("no route to host" in s for s in self.shell.said),
                        self.shell.said)

    def test_importing_with_no_show_open_does_nothing(self):
        self.read_the_feed()
        self.shell.current_show = None
        self.plugin.import_episodes()       # must not raise
        self.assertEqual(self.show.episodes(), [])
