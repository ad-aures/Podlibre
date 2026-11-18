"""Tests for this plugin.

The plugin is loaded the way Podlibre loads it, against a real show in a
temporary folder: no window, no Podlibre running, no network.

    python -m unittest discover -s tests

A plugin repository does not contain Podlibre. Point at a checkout of it:

    PODLIBRE=/path/to/Podlibre python -m unittest discover -s tests

A sibling folder called Podlibre is found without being told.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_podlibre = os.environ.get("PODLIBRE") or os.path.join(
    os.path.dirname(HERE), "Podlibre")
if os.path.isdir(_podlibre):
    sys.path.insert(0, _podlibre)

# The page is made of Qt widgets, and a test has no screen to put them on.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication              # noqa: E402

from podlibre import fields as F                        # noqa: E402
from podlibre import loader                             # noqa: E402
from podlibre.show import Show                          # noqa: E402
from podlibre.tasks import TaskRegistry                 # noqa: E402

#: The plugin's id is its folder's name, whatever you renamed it to.
PLUGIN_ID = os.path.basename(HERE)


class Window:
    """What Podlibre hands a plugin, as much of it as this one uses."""

    def __init__(self, show):
        self.current_show = show
        self.tasks = TaskRegistry()
        self.said = []

    def set_status(self, message):
        self.said.append(message)


class PluginTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="my-plugin-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "A show"), "A show")
        self.addCleanup(self.show.close)
        self.episodes = [self.show.add_episode(title)
                         for title in ("One", "Two", "Three")]
        self.window = Window(self.show)

        failures = []
        self.plugin, = loader.load_one(
            loader.manager(), PLUGIN_ID, HERE, context=self.window,
            report=failures.append)
        self.assertEqual(failures, [])
        self.show.register_fields(self.plugin.podlibre_fields())

    def note_on(self, episode):
        return self.show.field(F.EPISODE, episode.id, "my_note")

    def wait_for_the_work(self, seconds: float = 10) -> None:
        """`start()` runs the step on a thread named `<plugin id>:<step>`."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            if not any(thread.name.startswith(f"{PLUGIN_ID}:")
                       for thread in threading.enumerate()):
                return
            time.sleep(0.01)
        self.fail("the step did not finish")


class TestSaving(PluginTestCase):
    def setUp(self):
        super().setUp()
        self.plugin.on_event("current_info", {"id": self.episodes[0].id})

    def test_it_stores_what_was_typed(self):
        self.plugin.note.setText("  a quiet room  ")
        self.plugin.save()
        self.assertEqual(self.note_on(self.episodes[0]), "a quiet room")

    def test_it_says_something_the_user_can_read(self):
        """Out of the plugin's own catalogue, not a key."""
        self.plugin.note.setText("x")
        self.plugin.save()
        self.assertEqual(self.window.said, [self.plugin.t("saved")])
        self.assertNotEqual(self.plugin.t("saved"), "saved")


class TestTheLongOne(PluginTestCase):
    def test_it_notes_every_episode(self):
        self.plugin.note.setText("x")
        self.plugin.note_every_episode()
        self.wait_for_the_work()
        self.assertEqual([self.note_on(one) for one in self.episodes],
                         ["x", "x", "x"])

    def test_it_stops_when_the_user_says_so(self):
        """The behaviour that stops a plugin being unstoppable."""
        self.plugin.asked = "x"
        # Press Stop as soon as the first episode is done.
        self.window.tasks.listen(
            lambda task: task.done and not task.cancelled
            and self.window.tasks.cancel(task.id))
        self.plugin.run("my_step")
        self.assertEqual([self.note_on(one) for one in self.episodes],
                         ["x", None, None])


if __name__ == "__main__":
    unittest.main()
