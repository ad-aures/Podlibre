"""The base class a plugin inherits.

The point of it is that the file a plugin author writes is short, so these
tests are mostly about what a plugin does *not* have to write: no threading, no
task plumbing, no event-name matching, and never its own id.

The plugin used here is written exactly as the documentation tells somebody to
write one, and loaded by the real loader from a real directory -- the path that
breaks when a convention changes, and that nothing else would notice.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None

from PySide6.QtWidgets import QApplication, QLabel           # noqa: E402

from podlibre import fields as F                             # noqa: E402
from podlibre import i18n                                    # noqa: E402
from podlibre import workflow as W                           # noqa: E402
from podlibre.show import Show                               # noqa: E402
from podlibre.tasks import CANCELLED, TaskRegistry           # noqa: E402

if HAVE_PLUGGY:
    from podlibre import loader

#: Everything a plugin author writes, and nothing else.
A_WHOLE_PLUGIN = '''
    from PySide6.QtWidgets import QLabel

    from podlibre.plugin import Plugin, Step, Field


    class MoodPlugin(Plugin):
        """Tags an episode with how it feels."""

        name   = "Mood"
        uses   = ["network"]
        steps  = [Step("tag_mood", phase="enrich", requires=["summary"],
                       produces=["mood"])]
        fields = [Field("mood", on="episode", type="text")]

        def build(self):
            return QLabel("Mood")

        def run(self, step):
            self.ran = step
            self.thread = __import__("threading").current_thread().name
            with self.working("Tagging", total=2) as w:
                self.stopped_was = w.stopped
                w.step(1)
                w.step(2)
'''

#: One with no page at all, which is a complete plugin.
A_PLUGIN_WITH_NO_PAGE = '''
    from podlibre.plugin import Plugin, Step


    class UploadPlugin(Plugin):
        name  = "Upload"
        steps = [Step("publish_host", phase="publish")]

        def run(self, step):
            self.ran = step
'''


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class PluginTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-plugin-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(self._forget)
        self.root = os.path.join(self.tmp, "plugins")
        os.makedirs(self.root)

        self.show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("One")
        self.window = Window(self.show)

    def _forget(self):
        for name in [n for n in sys.modules if n.split(".")[0].endswith("_plugin")]:
            del sys.modules[name]
        while self.root in sys.path:
            sys.path.remove(self.root)

    def write(self, plugin_id: str, body: str, locales: dict | None = None):
        """A plugin on disk, with no __init__.py -- it does not need one."""
        directory = os.path.join(self.root, plugin_id)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "main.py"), "w", encoding="utf-8") as h:
            h.write(textwrap.dedent(body))
        catalogue = os.path.join(directory, "locales")
        os.makedirs(catalogue, exist_ok=True)
        for code, entries in (locales or {"en": {}}).items():
            with open(os.path.join(catalogue, f"{code}.po"), "w",
                      encoding="utf-8") as h:
                for key, value in entries.items():
                    h.write(f'msgid "{key}"\nmsgstr "{value}"\n\n')
        return directory

    def load(self, plugin_id: str, body: str, locales=None):
        self.write(plugin_id, body, locales)
        self.manager = loader.manager()
        failures = []
        loaded = loader.load_all(self.manager, [self.root], context=self.window,
                                 report=failures.append)
        self.assertEqual([str(f) for f in failures], [])
        return loaded[plugin_id][0]


    def _settle(self, seconds=10.0):
        """Wait for a plugin's worker thread to finish.

        `Plugin.start` names its threads `<plugin id>:<step>`, which is how a
        test tells a plugin's worker from the rest.
        """
        deadline = time.time() + seconds
        while time.time() < deadline:
            if not any(t.name.split(":")[0].endswith("_plugin")
                       for t in threading.enumerate()):
                return
            time.sleep(0.01)
        self.fail("the worker thread did not finish")


class Window:
    """Only what a plugin is allowed to assume about the shell."""

    def __init__(self, show):
        self.current_show = show
        self.tasks = TaskRegistry()
        self.said = []
        self.events = []

    def set_status(self, message):
        self.said.append(message)

    def emit_event(self, name, data=None):
        self.events.append((name, data or {}))
        return data or {}


class TestWhatAPluginDoesNotHaveToWrite(PluginTestCase):
    def test_it_never_names_itself(self):
        """The id is the folder name, read from the module. A plugin that
        declared its own id could get it wrong."""
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        self.assertEqual(plugin.id, "mood_plugin")

    def test_and_that_id_reaches_the_step_it_declares(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        step, = plugin.podlibre_activities()
        self.assertEqual(step.provides, ("mood_plugin",))

    def test_and_the_field_it_declares(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        field, = plugin.podlibre_fields()
        self.assertEqual(field.owner, "mood_plugin")

    def test_it_needs_no_dunder_init(self):
        directory = self.write("mood_plugin", A_WHOLE_PLUGIN)
        self.assertFalse(os.path.exists(os.path.join(directory, "__init__.py")))
        self.load("mood_plugin", A_WHOLE_PLUGIN)        # loads anyway

    def test_it_writes_no_threading_code(self):
        """`run` is called on a worker thread by the base class."""
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        plugin.start("tag_mood")
        self._settle()
        self.assertEqual(plugin.ran, "tag_mood")
        self.assertNotEqual(plugin.thread, threading.main_thread().name)

    def test_it_matches_no_event_names(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        plugin.on_event("current_info", {"id": self.episode.id})
        self.assertEqual(plugin.episode_id, self.episode.id)
        plugin.on_event("episode_closed", {})
        self.assertIsNone(plugin.episode_id)

    def test_an_event_it_does_not_know_passes_through(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        self.assertEqual(plugin.on_event("something_else", {"a": 1}), {"a": 1})


class TestTheWorkItDoes(PluginTestCase):
    def test_a_task_appears_so_it_can_be_watched_and_stopped(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        plugin.start("tag_mood")
        self._settle()
        titles = [task.title for task in self.window.tasks.all()]
        self.assertEqual(titles, ["Tagging"])
        self.assertEqual(self.window.tasks.all()[0].owner, "mood_plugin")

    def test_the_task_is_finished_even_when_the_work_raises(self):
        """A task left running for ever is worse than the error."""
        plugin = self.load("angry_plugin", '''
            from podlibre.plugin import Plugin

            class AngryPlugin(Plugin):
                name = "Angry"

                def run(self, step):
                    with self.working("Trying"):
                        raise RuntimeError("no")
        ''')
        plugin.start("whatever")
        self._settle(seconds=10.0)
        self.assertFalse(self.window.tasks.running(), "a task was left running")
        self.assertTrue(any("no" in said for said in self.window.said),
                        self.window.said)

    def test_stopping_reaches_the_loop(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        plugin.start("tag_mood")
        self._settle()
        self.assertFalse(plugin.stopped_was)

    def test_it_says_so_when_the_work_fails(self):
        plugin = self.load("angry_plugin", '''
            from podlibre.plugin import Plugin

            class AngryPlugin(Plugin):
                name = "Angry"
                def run(self, step):
                    raise ValueError("bad feed")
        ''')
        plugin.start("x")
        self._settle()
        self.assertTrue(any("bad feed" in said for said in self.window.said))

    def test_and_tells_the_others_when_it_worked(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        plugin.start("tag_mood")
        self._settle()
        self.assertIn("show_changed", [n for n, _ in self.window.events])


class TestAPluginWithNoPage(PluginTestCase):
    """A step, a run, and nothing else -- what an uploader wants to be."""

    def test_it_loads(self):
        plugin = self.load("upload_plugin", A_PLUGIN_WITH_NO_PAGE)
        self.assertIsNone(plugin.page)

    def test_it_still_declares_its_step(self):
        plugin = self.load("upload_plugin", A_PLUGIN_WITH_NO_PAGE)
        self.assertEqual([s.id for s in plugin.podlibre_activities()],
                         ["publish_host"])

    def test_and_declaring_nothing_else_is_fine(self):
        plugin = self.load("upload_plugin", A_PLUGIN_WITH_NO_PAGE)
        self.assertEqual(plugin.podlibre_fields(), [])
        self.assertEqual(plugin.podlibre_uses(), [])


class TestItsOwnWords(PluginTestCase):
    def test_strings_come_from_the_plugins_own_catalogue(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN,
                           locales={"en": {"hello": "Good evening"}})
        self.assertEqual(plugin.t("hello"), "Good evening")

    def test_the_step_is_named_from_it(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN,
                           locales={"en": {"activity.tag_mood.title": "Mood"}})
        self.assertEqual(plugin.podlibre_activities()[0].title, "Mood")

    def test_a_language_change_is_followed(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN, locales={
            "en": {"hello": "Good evening"},
            "fr": {"hello": "Bonsoir"}})
        self.assertEqual(plugin.t("hello"), "Good evening")
        plugin.on_event("language_changed", {"language": "fr"})
        self.assertEqual(plugin.t("hello"), "Bonsoir")


class TestWhatItDeclares(PluginTestCase):
    def test_a_word_outside_the_vocabulary_is_dropped(self):
        plugin = self.load("inventive_plugin", '''
            from podlibre.plugin import Plugin

            class InventivePlugin(Plugin):
                name = "Inventive"
                uses = ["network", "completely harmless, we promise"]
        ''')
        self.assertEqual(plugin.podlibre_uses(), ["network"])

    def test_a_step_can_replace_one_podlibre_ships(self):
        plugin = self.load("whisper_plugin", '''
            from podlibre.plugin import Plugin, Step

            class WhisperPlugin(Plugin):
                name  = "Whisper"
                steps = [Step("transcribe", phase="transcribe")]
        ''')
        known = W.registry(plugin.podlibre_activities())
        self.assertEqual(known["transcribe"].provides, ("whisper_plugin",))

    def test_what_a_step_requires_reaches_the_engine(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        step, = plugin.podlibre_activities()
        self.assertEqual(step.requires, ("summary",))
        self.assertEqual(step.produces, ("mood",))

    def test_the_field_it_declares_is_usable_by_the_show(self):
        plugin = self.load("mood_plugin", A_WHOLE_PLUGIN)
        self.show.register_fields(plugin.podlibre_fields())
        self.show.set_field(F.EPISODE, self.episode.id, "mood", "calm")
        self.assertEqual(self.show.field(F.EPISODE, self.episode.id, "mood"),
                         "calm")


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestSwitchingAPluginOff(PluginTestCase):
    """Switching one off has to take effect, not just be remembered.

    A switch that is remembered and does nothing until the next launch is the
    kind of setting people stop trusting.
    """

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher
        from podlibre.commands import Registry
        from podlibre.library import Library
        from podlibre.ui.window import MainWindow

        self.launcher = launcher
        self.write("mood_plugin", A_WHOLE_PLUGIN)
        library = Library(os.path.join(self.tmp, "library.json"))
        self.real = MainWindow(Registry(), library=library,
                               tasks=TaskRegistry())
        self.addCleanup(self.real.deleteLater)
        self.real.current_show = self.show
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))

    def switch(self, on):
        self.launcher.switch_plugin(self.real, self.show, "mood_plugin", on)

    def test_it_starts_loaded(self):
        self.assertIn("mood_plugin", self.real.plugins.loaded)

    def test_switching_off_stops_it_hearing_events(self):
        self.switch(False)
        names = [n for n, _ in self.real.plugin_manager.list_name_plugin()]
        self.assertFalse(any("mood_plugin" in name for name in names), names)

    def test_switching_off_takes_its_page_away(self):
        self.assertIn("mood_plugin", self.real.pages)
        self.switch(False)
        self.assertNotIn("mood_plugin", self.real.pages)

    def test_switching_off_gives_its_step_back_to_nobody(self):
        self.assertEqual(self.real.plugin_for("tag_mood"), "mood_plugin")
        self.switch(False)
        self.assertIsNone(self.real.plugin_for("tag_mood"))

    def test_it_is_remembered(self):
        self.switch(False)
        self.assertFalse(self.real.plugins.is_enabled("mood_plugin"))

    def test_switching_it_back_on_brings_everything_back(self):
        self.switch(False)
        self.switch(True)
        self.assertIn("mood_plugin", self.real.plugins.loaded)
        self.assertIn("mood_plugin", self.real.pages)
        self.assertEqual(self.real.plugin_for("tag_mood"), "mood_plugin")

    def test_it_is_still_listed_while_off_so_it_can_come_back(self):
        """A plugin that vanished from the list could never be re-enabled.

        Asked for the way the screen asks for it: the rows are built when the
        Plugins screen is opened, not at startup, so that describing a plugin
        that is switched off -- which means importing it -- is not paid for on
        every launch.
        """
        import podlibre.__main__ as M

        self.switch(False)
        rows = {row["id"]: row for row in M.plugin_rows(self.real)}
        self.assertIn("mood_plugin", rows)
        self.assertFalse(rows["mood_plugin"]["enabled"])

    def test_and_it_still_says_what_it_would_do(self):
        """Switching one off must not make it anonymous."""
        import podlibre.__main__ as M

        self.switch(False)
        row = {r["id"]: r for r in M.plugin_rows(self.real)}["mood_plugin"]
        self.assertTrue(row["steps"], "a switched-off plugin lost its steps")
        self.assertTrue(row["name"])

    def test_a_disabled_plugin_is_not_loaded_at_startup(self):
        from podlibre.commands import Registry
        from podlibre.library import Library
        from podlibre.ui.window import MainWindow

        self.switch(False)
        library = Library(os.path.join(self.tmp, "library2.json"))
        window = MainWindow(Registry(), library=library, tasks=TaskRegistry())
        self.addCleanup(window.deleteLater)
        self.launcher.load_plugins(window, self.show, extra=[self.root],
                                   state=os.path.join(self.tmp, "settings.json"))
        self.assertNotIn("mood_plugin", window.plugins.loaded)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestStopping(PluginTestCase):
    """The Stop button has to reach the loop.

    `TaskRegistry.cancel` sets `Task.cancelled` and leaves the state `running`
    until the worker notices -- so asking whether the state is CANCELLED is a
    question that can never be true while the body is still going. That is the
    whole of what Stop is, so it is worth a test of its own.
    """

    SLOW = '''
        import time

        from podlibre.plugin import Plugin


        class SlowPlugin(Plugin):
            name = "Slow"

            def run(self, step):
                self.saw_stop = False
                with self.working("Slowly", total=1000) as w:
                    for n in range(1000):
                        if w.stopped:
                            self.saw_stop = True
                            break
                        time.sleep(0.001)
                        w.step(n)
    '''

    def test_pressing_stop_breaks_the_loop(self):
        import time

        plugin = self.load("slow_plugin", self.SLOW)
        plugin.start("whatever")

        deadline = time.time() + 10
        while time.time() < deadline and not self.window.tasks.running():
            time.sleep(0.005)
        running = self.window.tasks.running()
        self.assertTrue(running, "the task never appeared")

        self.window.tasks.cancel(running[0].id)

        deadline = time.time() + 10
        while time.time() < deadline:
            if getattr(plugin, "saw_stop", False):
                break
            time.sleep(0.005)
        self.assertTrue(getattr(plugin, "saw_stop", False),
                        "Stop never reached the loop")

    def test_and_the_task_is_finished_afterwards(self):
        import time

        plugin = self.load("slow_plugin", self.SLOW)
        plugin.start("whatever")
        deadline = time.time() + 10
        while time.time() < deadline and not self.window.tasks.running():
            time.sleep(0.005)
        self.window.tasks.cancel(self.window.tasks.running()[0].id)

        deadline = time.time() + 10
        while time.time() < deadline:
            if not self.window.tasks.running():
                return
            time.sleep(0.005)
        self.fail("the task was left running after the loop stopped")


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAStepThatKnowsWhenItIsDone(PluginTestCase):
    """A step that can see its own evidence should not need a mark.

    A mark is a second record of something the show already knows, and the two
    can disagree -- a file deleted outside Podlibre leaves a step still ticked.
    """

    SOURCE = '''
        from podlibre.plugin import Plugin, Step


        class SeeingPlugin(Plugin):
            name = "Seeing"
            steps = [Step("look", complete=lambda context: True)]
    '''

    def test_a_step_can_say_how_to_tell(self):
        plugin = self.load("seeing_plugin", self.SOURCE)
        activity = plugin.podlibre_activities()[0]
        self.assertIsNotNone(activity.complete,
                             "the step's own test was dropped on the way")
        self.assertTrue(activity.complete(None))

    def test_a_step_that_does_not_say_leaves_it_to_the_user(self):
        plugin = self.load("quiet_plugin", '''
        from podlibre.plugin import Plugin, Step


        class QuietPlugin(Plugin):
            name = "Quiet"
            steps = [Step("wait")]
    ''')
        self.assertIsNone(plugin.podlibre_activities()[0].complete)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestTellingOnePluginOnly(PluginTestCase):
    """An event can be aimed at one plugin's instances.

    Switching a plugin on while an episode is open is the case this exists for:
    the new plugin never heard which episode that is, and announcing it again
    to everybody means every other plugin redoes its reading for nothing.
    """

    LISTENER = """
        from podlibre.plugin import Plugin


        class CountingPlugin(Plugin):
            name = "Counting"

            def build(self):
                self.heard = 0
                return None

            def episode_opened(self, episode_id, values):
                self.heard += 1
    """

    def setUp(self):
        super().setUp()
        from podlibre.commands import Registry
        from podlibre.library import Library
        from podlibre.ui.window import MainWindow

        self.write("first_plugin", self.LISTENER)
        self.write("second_plugin", self.LISTENER.replace("Counting", "Other"))

        library = Library(os.path.join(self.tmp, "library.json"))
        self.real = MainWindow(Registry(), library=library, tasks=TaskRegistry())
        self.addCleanup(self.real.deleteLater)
        self.real.current_show = self.show

        manager = loader.manager()
        self.real.plugin_manager = manager
        failures = []
        loaded = loader.load_all(manager, [self.root], context=self.real,
                                 report=failures.append)
        self.assertEqual([str(f) for f in failures], [])
        self.first = loaded["first_plugin"][0]
        self.second = loaded["second_plugin"][0]

    def test_only_the_named_plugin_hears_it(self):
        self.real.emit_event("current_info", {"id": 1}, only=[self.second])

        self.assertEqual(self.second.heard, 1,
                         "the plugin it was aimed at missed it")
        self.assertEqual(self.first.heard, 0,
                         "it went to a plugin it was not aimed at")

    def test_with_nobody_named_everybody_hears_it(self):
        self.real.emit_event("current_info", {"id": 1})
        self.assertEqual((self.first.heard, self.second.heard), (1, 1))


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestWorkThatNeverRegistersItself(PluginTestCase):
    """A step that does not open a `working()` block is still a task.

    Thread ownership used to sit on the plugin: the base class made the thread
    and a task appeared only if the author remembered to ask for one. Work that
    forgot could not be seen, attributed, stopped or waited for -- and nothing
    said so. The registry makes the thread now, so the task exists either way.
    """

    FORGETFUL = '''
        import time

        from podlibre.plugin import Plugin


        class ForgetfulPlugin(Plugin):
            name = "Forgetful"

            def run(self, step):
                time.sleep(0.05)
    '''

    def test_it_still_shows_up_as_a_task(self):
        plugin = self.load("forgetful_plugin", self.FORGETFUL)
        plugin.start("tag_mood")
        self._settle()

        tasks = self.window.tasks.all()
        self.assertEqual(len(tasks), 1, "the work was invisible")
        self.assertEqual(tasks[0].owner, "forgetful_plugin")

    def test_and_it_is_finished_rather_than_left_running(self):
        plugin = self.load("forgetful_plugin", self.FORGETFUL)
        plugin.start("tag_mood")
        self._settle()
        self.assertFalse(self.window.tasks.running())

    def test_work_that_raises_is_recorded_on_the_task(self):
        plugin = self.load("angry_plugin", '''
            from podlibre.plugin import Plugin


            class AngryPlugin(Plugin):
                name = "Angry"

                def run(self, step):
                    raise ValueError("bad feed")
        ''')
        plugin.start("x")
        self._settle()

        failed = [task for task in self.window.tasks.all() if task.error]
        self.assertTrue(failed, "the failure left no trace on the Tasks screen")
        self.assertIn("bad feed", failed[0].error)
        self.assertEqual(failed[0].state, "failed")


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestWhereAPluginKeepsThings(PluginTestCase):
    """A plugin had nowhere to keep what the user chose.

    Transcription will want a model, an uploader will want a server. Without a
    place for them each plugin invents its own file beside the application's.
    """

    KEEPER = '''
        from podlibre.plugin import Plugin


        class KeeperPlugin(Plugin):
            name = "Keeper"

            def remember(self, value):
                self.settings.set("model", value)

            def recall(self):
                return self.settings.get("model", "base")
    '''

    def setUp(self):
        super().setUp()
        from podlibre.settings import Settings
        self.window.settings = Settings(os.path.join(self.tmp, "settings.json"))

    def test_what_it_keeps_comes_back(self):
        plugin = self.load("keeper_plugin", self.KEEPER)
        self.assertEqual(plugin.recall(), "base")
        plugin.remember("small")
        self.assertEqual(plugin.recall(), "small")

    def test_it_is_kept_under_this_plugins_own_name(self):
        plugin = self.load("keeper_plugin", self.KEEPER)
        plugin.remember("small")
        self.assertEqual(
            self.window.settings.plugin("keeper_plugin").get("model"), "small")
        self.assertIsNone(
            self.window.settings.plugin("somebody_else").get("model"))

    def test_a_shell_with_no_settings_is_not_an_error(self):
        """A plugin may be loaded by something that keeps nothing."""
        del self.window.settings
        plugin = self.load("keeper_plugin", self.KEEPER)
        self.assertIsNone(plugin.settings)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestTheScreenKeepsUpWithTheSwitch(PluginTestCase):
    """Switching one off while looking at the list must redraw the list.

    The rows are built when the screen is opened, so that describing a plugin
    that is switched off -- which means importing it -- is not paid for on every
    launch. The trap is the screen that is *already* open: redrawing the cards
    from rows built before the switch shows the old answer, and the switch
    springs back to where it was.
    """

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher
        from podlibre.commands import Registry
        from podlibre.library import Library
        from podlibre.ui.window import MainWindow

        self.launcher = launcher
        self.write("mood_plugin", A_WHOLE_PLUGIN)
        library = Library(os.path.join(self.tmp, "library.json"))
        self.real = MainWindow(Registry(), library=library, tasks=TaskRegistry())
        self.addCleanup(self.real.deleteLater)
        self.real.current_show = self.show
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        self.real.show_page("plugins")
        self.real.show()
        self.addCleanup(self.real.hide)
        QApplication.processEvents()

    def switches(self):
        """How many switches are on and off. The shipped plugins are here too."""
        from podlibre.ui.screens import CheckBox

        boxes = self.real.plugins_page.findChildren(CheckBox)
        return [box.isChecked() for box in boxes]

    def said(self):
        """What the screen actually shows.

        Only the visible labels: the note saying a plugin is off is always
        built, and hidden while it is on so that the card keeps its size.
        """
        from PySide6.QtWidgets import QLabel

        page = self.real.plugins_page
        return " ".join(label.text() for label in page.findChildren(QLabel)
                        if label.isVisibleTo(page))

    def test_switching_off_redraws_the_card(self):
        self.assertNotIn("Switched off", self.said())

        self.real.plugins_page.switched.emit("mood_plugin", False)
        QApplication.processEvents()

        self.assertIn("Switched off", self.said(),
                      "the list still shows the plugin as switched on")

    def test_the_switch_does_not_spring_back(self):
        self.real.plugins_page.switched.emit("mood_plugin", False)
        QApplication.processEvents()

        self.assertEqual(self.switches().count(False), 1,
                         "the switch went back to where it was")
        self.assertFalse(self.real.plugins.is_enabled("mood_plugin"))

    def test_and_switching_it_on_again_redraws_too(self):
        self.real.plugins_page.switched.emit("mood_plugin", False)
        QApplication.processEvents()
        self.real.plugins_page.switched.emit("mood_plugin", True)
        QApplication.processEvents()

        self.assertNotIn("Switched off", self.said())
        self.assertEqual(self.switches().count(False), 0)
        self.assertTrue(self.real.plugins.is_enabled("mood_plugin"))
