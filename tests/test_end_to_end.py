"""From a button in the window to a row in the database.

Every layer is tested on its own elsewhere. This is the one that goes through
all of them at once: a user presses a button on a screen built from a plugin's
view file, the window hands it to a runner, the runner wakes a worker in another
process, the worker asks the supervisor for things, the capability gate decides,
and episodes appear in a show file.

It is slow by the standards of this suite — it starts a Python interpreter — and
it is worth it. The layers are easy to keep working separately and easy to break
between, and nothing else here would notice.

Runs headless; no display and no network.
"""
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer                 # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton       # noqa: E402

from podlibre import capabilities as C                        # noqa: E402
from podlibre import fields as F                              # noqa: E402
from podlibre import i18n                                     # noqa: E402
from podlibre.commands import Registry                        # noqa: E402
from podlibre.library import Library                          # noqa: E402
from podlibre.manifest import load as load_manifest           # noqa: E402
from podlibre.show import Show                                # noqa: E402
from podlibre.tasks import TaskRegistry                       # noqa: E402
from podlibre.ui.runner import PluginRunner                   # noqa: E402
from podlibre.ui.views import load as load_view               # noqa: E402
from podlibre.ui.window import MainWindow                     # noqa: E402

PLUGIN = os.path.join(ROOT, "plugins", "rss_import")
LOCALES = os.path.join(ROOT, "locales")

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


class Feed:
    """Serves the feed above, and records what was asked for."""

    def __init__(self):
        self.fetched = []

    def get(self, url, **kw):
        self.fetched.append(url)

        class Response:
            status_code = 200
            text = FEED
            headers = {"content-type": "application/rss+xml"}
        return Response()


class EndToEndTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(LOCALES, "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-e2e-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

        self.library = Library(os.path.join(self.tmp, "library.json"))
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "")
        self.addCleanup(self.show.close)
        self.feed = Feed()

        catalogue = i18n.load(os.path.join(PLUGIN, "locales"))
        self.manifest = load_manifest(PLUGIN, bundled=True,
                                      translate=catalogue.get)
        self.show.register_fields(self.manifest.fields)

        self.window = MainWindow(Registry(), library=self.library,
                                 tasks=TaskRegistry())
        self.addCleanup(self.window.deleteLater)

        self.runner = PluginRunner(
            PLUGIN, bundled=True, show=self.show, tasks=self.window.tasks,
            gate=C.default_gate(transport=self.feed), parent=self.window)
        self.addCleanup(self.runner.stop)

        surface = self.manifest.surfaces[0]
        self.screen = self.window.mount_plugin_screen(
            self.manifest.id, self.manifest.name,
            load_view(self.manifest.view_path(surface)), self.runner,
            translate=catalogue.get)
        self.runner.start()
        self.wait_for(self.runner.started)

    # -- waiting, without sleeping ----------------------------------------
    def wait_for(self, signal, seconds: float = 20.0):
        """Spin the event loop until *signal* fires, or fail saying it did not."""
        loop = QEventLoop()
        got = []
        signal.connect(lambda *args: (got.append(args), loop.quit()))
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(int(seconds * 1000))
        loop.exec()
        if not got:
            self.fail(f"nothing happened within {seconds} seconds")
        return got[0]

    def press(self, label: str) -> None:
        """Press the button a user would press, by the words on it."""
        for button in self.screen.findChildren(QPushButton):
            if button.text() == label:
                button.click()
                return
        self.fail(f"no button saying {label!r}; there is "
                  f"{[b.text() for b in self.screen.findChildren(QPushButton)]}")


class TestTheWholeWay(EndToEndTestCase):
    def test_the_plugin_loaded_into_its_own_process(self):
        self.assertTrue(self.runner.process.alive())
        self.assertNotEqual(self.runner.process.process.pid, os.getpid())

    def test_the_screen_was_built_from_the_plugins_own_file(self):
        """Nothing in the window knows what RSS is."""
        self.assertIn("url", self.screen._fields)
        labels = [b.text() for b in self.screen.findChildren(QPushButton)]
        self.assertIn("Read the feed", labels)

    def test_reading_a_feed_fills_the_screen_and_writes_nothing(self):
        self.screen._fields["url"].setText("https://ondescourtes.fr/feed.xml")
        self.press("Read the feed")
        command, result = self.wait_for(self.runner.finished)

        self.assertEqual(command, "rss_import.read_feed")
        self.assertEqual(result["counts"]["episodes"], 2)
        # The list on screen filled itself from a key in the result.
        self.assertEqual(self.screen._lists["episodes"].count(), 2)
        self.assertIn("Le son du silence",
                      self.screen._lists["episodes"].item(0).text())
        # And nothing was imported, because reading is not importing.
        self.assertEqual(self.show.episodes(), [])

    def test_importing_reaches_the_database(self):
        self.screen._fields["url"].setText("https://ondescourtes.fr/feed.xml")
        self.press("Import the selected episodes")
        command, result = self.wait_for(self.runner.finished)

        self.assertEqual(command, "rss_import.import_episodes")
        self.assertEqual(result["episodes"], 2)
        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Le son du silence", "Micros de poche"])
        self.assertEqual(self.show.show_field("author"), "Camille Roux")
        # A field the plugin declared in its own manifest.
        first = self.show.episodes()[0]
        self.assertEqual(self.show.field(F.EPISODE, first.id, "source_guid"),
                         "oc-014")

    def test_the_window_never_made_the_request(self):
        """The supervisor fetches; the plugin asks; the window only draws."""
        self.screen._fields["url"].setText("https://ondescourtes.fr/feed.xml")
        self.press("Read the feed")
        self.wait_for(self.runner.finished)
        self.assertEqual(self.feed.fetched, ["https://ondescourtes.fr/feed.xml"])

    def test_a_refused_host_never_reaches_the_transport(self):
        """Granting nothing leaves the plugin running and the network shut."""
        self.runner.stop()
        refused = PluginRunner(
            PLUGIN, bundled=True, show=self.show, tasks=self.window.tasks,
            gate=C.default_gate(transport=self.feed),
            grant=C.Grant.nothing(self.manifest), parent=self.window)
        self.addCleanup(refused.stop)
        refused.start()
        self.wait_for(refused.started)

        refused.call("rss_import.read_feed", url="https://ondescourtes.fr/feed.xml")
        command, message = self.wait_for(refused.failed)

        self.assertEqual(command, "rss_import.read_feed")
        self.assertIn("net", message)
        self.assertEqual(self.feed.fetched, [])

    def test_a_task_appears_while_it_works(self):
        self.screen._fields["url"].setText("https://ondescourtes.fr/feed.xml")
        self.press("Import the selected episodes")
        self.wait_for(self.runner.finished)
        titles = [t.title for t in self.window.tasks.all()]
        self.assertTrue(titles, "importing should have registered a task")
        self.assertTrue(all(t.owner == "rss_import"
                            for t in self.window.tasks.all()))


if __name__ == "__main__":
    unittest.main()


class TestChoosingWhatToImport(EndToEndTestCase):
    """Selecting rows and pressing the button, which is what a user does."""

    def read_the_feed(self):
        self.screen._fields["url"].setText("https://ondescourtes.fr/feed.xml")
        self.press("Read the feed")
        self.wait_for(self.runner.finished)

    def test_a_selection_reaches_the_command_under_the_right_name(self):
        """The list is called `episodes`; the command wants `guids`."""
        self.read_the_feed()
        self.screen._lists["episodes"].item(1).setSelected(True)
        self.assertEqual(self.screen.values()["guids"], ["oc-013"])

    def test_only_the_chosen_episode_is_imported(self):
        self.read_the_feed()
        self.screen._lists["episodes"].item(1).setSelected(True)
        self.press("Import the selected episodes")
        _command, result = self.wait_for(self.runner.finished)

        self.assertEqual(result["episodes"], 1)
        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Micros de poche"])

    def test_choosing_nothing_imports_everything(self):
        self.read_the_feed()
        self.press("Import the selected episodes")
        _command, result = self.wait_for(self.runner.finished)
        self.assertEqual(result["episodes"], 2)
