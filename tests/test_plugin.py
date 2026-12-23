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
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None

from PySide6.QtWidgets import QApplication, QLabel           # noqa: E402

from podlibre import fields as F                             # noqa: E402
from podlibre import i18n                                    # noqa: E402
from podlibre import workflow as W                           # noqa: E402
from podlibre.show import Show, ShowError                    # noqa: E402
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

    def load(self, plugin_id: str, body: str, locales=None, into=None):
        """Write a plugin and load it. *into* is a real window, if one is wanted.

        Everything a plugin may assume about the shell is on the stand-in
        `Window` below; a test needs the real one only when it is about what the
        shell itself does with an event.
        """
        self.write(plugin_id, body, locales)
        return self.load_written(plugin_id, into=into)

    def load_written(self, plugin_id: str | None = None, into=None):
        """Load every plugin `write()` has put on disk.

        Returns the one named, or `{id: instance}` for all of them when no name
        is given -- they share one manager, which is what a test about several
        plugins hearing the same event needs.
        """
        context = into if into is not None else self.window
        self.manager = loader.manager()
        if into is not None:
            into.plugin_manager = self.manager
        failures = []
        loaded = loader.load_all(self.manager, [self.root], context=context,
                                 report=failures.append)
        self.assertEqual([str(f) for f in failures], [])
        if plugin_id is not None:
            return loaded[plugin_id][0]
        return {name: instances[0] for name, instances in loaded.items()}

    def real_window(self):
        """A real MainWindow on this test's show.

        Deliberately does not load any plugins: the tests that want one differ
        on whether they go through the loader or the launcher, and that
        difference is the point of several of them.
        """
        from podlibre.commands import Registry
        from podlibre.library import Library
        from podlibre.ui.window import MainWindow

        library = Library(os.path.join(self.tmp, "library.json"))
        window = MainWindow(Registry(), library=library, tasks=TaskRegistry())
        self.addCleanup(window.deleteLater)
        window.current_show = self.show
        return window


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
        #: What was handed to Podlibre's player, and how it was asked for.
        self.played = []
        self.asked = []
        self.paused = 0

    def play_episode(self, title, clips, folder="", *, at=None,
                     reveal=True):
        self.played.append((title, list(clips), folder))
        self.asked.append((at, reveal))
        return bool(clips)

    def playhead(self):
        if not self.played:
            return None
        _title, clips, _folder = self.played[-1]
        return tuple(path for path, _length in clips), self.asked[-1][0], True

    def pause_player(self):
        self.paused += 1

    def set_status(self, message):
        self.said.append(message)

    def emit_event(self, name, data=None):
        self.events.append((name, data or {}))
        return data or {}


class TestListeningToTheOpenEpisode(PluginTestCase):
    """`listen` hands the episode to the one player there is, in the drawer.

    A plugin that played audio itself needed a Stop button, a worker thread
    and a progress bar of its own -- and two of them playing at once is two
    recordings at once.
    """

    def plugin(self):
        one = self.load("mood_plugin", A_WHOLE_PLUGIN)
        one.episode_id = self.episode.id
        return one

    def a_clip(self, name: str, length: int) -> None:
        self.show.add_clip(self.episode.id, name, length)

    def test_it_hands_over_the_episode_and_its_clips(self):
        self.a_clip("one.wav", 1000)
        self.a_clip("two.wav", 2000)
        self.assertTrue(self.plugin().listen())
        (title, clips, folder), = self.window.played
        self.assertEqual(title, self.episode.title)
        self.assertEqual(folder, self.show.directory)
        self.assertEqual([os.path.basename(path) for path, _ in clips],
                         ["one.wav", "two.wav"])
        self.assertEqual([length for _path, length in clips], [1000, 2000])

    def test_and_the_paths_are_where_the_files_really_are(self):
        """A clip's source is relative to the show's folder, and a player
        cannot open a relative path."""
        self.a_clip("one.wav", 1000)
        self.plugin().listen()
        (path, _length), = self.window.played[0][1]
        self.assertTrue(os.path.isabs(path), path)
        self.assertTrue(path.startswith(self.show.directory), path)

    def test_an_episode_with_no_audio_plays_nothing(self):
        self.assertFalse(self.plugin().listen())
        self.assertEqual(self.window.played, [])

    def test_and_so_does_a_shell_with_no_player(self):
        """A plugin may be loaded by something that is not the window --
        the Plugins screen describes one by importing it."""
        class Bare:
            """A shell with a show open and no player at all."""

            current_show = self.show

        self.a_clip("one.wav", 1000)
        one = self.plugin()
        one.window = Bare()
        self.assertFalse(one.listen())


class TestListeningToSomethingElse(PluginTestCase):
    """A page may have something of its own worth hearing: what a step
    would write, before it writes it. It still goes through the one player.
    """

    def plugin(self):
        one = self.load("mood_plugin", A_WHOLE_PLUGIN)
        one.episode_id = self.episode.id
        return one

    def test_clips_of_its_own_are_what_is_played(self):
        self.show.add_clip(self.episode.id, "one.wav", 1000)
        self.assertTrue(self.plugin().listen([("/tmp/try.wav", 400)],
                                             title="A try"))
        (title, clips, _folder), = self.window.played
        self.assertEqual(title, "A try")
        self.assertEqual(clips, [("/tmp/try.wav", 400)])

    def test_and_none_of_its_own_plays_nothing(self):
        """An empty list is not "the episode instead": the page asked for
        its own and had none."""
        self.show.add_clip(self.episode.id, "one.wav", 1000)
        self.assertFalse(self.plugin().listen([]))
        self.assertEqual(self.window.played, [])

    def test_they_do_not_need_an_episode_to_be_open(self):
        one = self.plugin()
        one.episode_id = None
        self.assertTrue(one.listen([("/tmp/try.wav", 400)]))

    def test_it_can_start_part_of_the_way_in(self):
        self.plugin().listen([("/tmp/try.wav", 4000)], at=1500)
        self.assertEqual(self.window.asked, [(1500, True)])

    def test_and_leave_the_drawer_shut(self):
        """A page that draws the sound itself would have the drawer open
        over what the listening was for."""
        self.plugin().listen([("/tmp/try.wav", 4000)], reveal=False)
        self.assertEqual(self.window.asked, [(None, False)])

    def test_unless_told_otherwise_the_drawer_opens_and_nothing_is_sought(self):
        """No place asked for is not "the start": an episode paused half
        way through carries on from there."""
        self.show.add_clip(self.episode.id, "one.wav", 1000)
        self.plugin().listen()
        self.assertEqual(self.window.asked, [(None, True)])


class TestKnowingWhereThePlayerIs(PluginTestCase):
    """For a page that draws something about what is playing."""

    def plugin(self):
        one = self.load("mood_plugin", A_WHOLE_PLUGIN)
        one.episode_id = self.episode.id
        return one

    def test_nothing_loaded_is_none_and_not_zero(self):
        self.assertIsNone(self.plugin().playhead())

    def test_it_says_which_files_how_far_in_and_whether_it_moves(self):
        one = self.plugin()
        one.listen([("/tmp/try.wav", 4000)], at=1500)
        self.assertEqual(one.playhead(), (("/tmp/try.wav",), 1500, True))

    def test_a_page_can_stop_what_it_started(self):
        one = self.plugin()
        one.hush()
        self.assertEqual(self.window.paused, 1)

    def test_a_shell_with_no_player_has_no_playhead_and_nothing_to_stop(self):
        class Bare:
            """A shell with a show open and no player at all."""

            current_show = self.show

        one = self.plugin()
        one.window = Bare()
        self.assertIsNone(one.playhead())
        one.hush()                                  # and does not raise


class TestAskingForAThemeColour(unittest.TestCase):
    """A widget a plugin paints itself is out of the stylesheet's reach."""

    def test_a_token_comes_back_as_a_colour(self):
        from podlibre.plugin import Plugin

        colour = Plugin.colour("accent")
        self.assertRegex(colour, r"^#[0-9a-fA-F]{6}$")

    def test_every_token_a_theme_has_can_be_asked_for(self):
        from podlibre.plugin import Plugin
        from podlibre.ui import theme

        for token in theme.palette(theme.in_force()):
            self.assertTrue(Plugin.colour(token).startswith("#"), token)

    def test_it_is_the_theme_in_force_and_not_one_kept(self):
        """Asked at the moment of painting, so a change of theme reaches a
        page already on screen."""
        from podlibre import paths
        from podlibre.plugin import Plugin
        from podlibre.ui import theme

        themes = theme.discover(paths.THEMES)
        before = theme.in_force()
        self.addCleanup(theme.use, before)
        seen = set()
        for one in ("light", "dark"):
            theme.use(themes[one])
            seen.add(Plugin.colour("window"))
        self.assertEqual(len(seen), 2)

    def test_a_token_no_theme_has_is_an_error_and_not_black(self):
        from podlibre.plugin import Plugin

        with self.assertRaises(KeyError):
            Plugin.colour("no_such_colour")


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


A_SLOW_PLUGIN = '''
    import threading

    from podlibre.plugin import Plugin, Step


    class SlowPlugin(Plugin):
        steps = [Step("slow")]

        def build(self):
            self.go_on = threading.Event()
            self.under_way = threading.Event()

        def run(self, step):
            self.under_way.set()
            self.go_on.wait(10)
            self.wrote_to = (self.show, self.episode_id)
'''


class TestTheWorkItDoes(PluginTestCase):
    def test_work_ends_on_the_episode_it_began_on(self):
        """`self.show` and `self.episode_id` follow the window, and a long
        step outlasts what the window has open: an import finished on
        whichever episode had been opened meanwhile."""
        plugin = self.load("slow_plugin", A_SLOW_PLUGIN)
        began_on = self.window.current_show
        plugin.on_event("current_info", {"id": 7})
        plugin.start("slow")
        self.assertTrue(plugin.under_way.wait(10))

        self.window.current_show = None
        plugin.on_event("current_info", {"id": 8})
        plugin.go_on.set()
        self._settle()

        self.assertEqual(plugin.wrote_to, (began_on, 7))
        self.assertEqual(plugin.episode_id, 8)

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

    def test_and_redraws_itself_first_of_all(self):
        """The bus skips the plugin that wrote, so that one writing inside
        `show_changed` does not wake itself forever -- which left the one
        page certain to be out of date after a step, the page of the plugin
        that ran it, as the one page nobody redrew. Two of the three bundled
        plugins had the bug and neither author could have known."""
        plugin = self.load("quiet_plugin", '''
            from podlibre.plugin import Plugin

            class QuietPlugin(Plugin):
                name = "Quiet"
                redrawn = 0

                def run(self, step):
                    pass

                def show_changed(self):
                    type(self).redrawn += 1
        ''')
        plugin.start("whatever")
        self._settle()
        self.assertEqual(plugin.redrawn, 1)


class TestAPluginWithNoPage(PluginTestCase):
    """A step, a run, and nothing else -- what an uploader wants to be."""

    def test_it_loads(self):
        plugin = self.load("upload_plugin", A_PLUGIN_WITH_NO_PAGE)
        self.assertIsNone(plugin.page)

    def test_it_still_declares_its_step(self):
        plugin = self.load("upload_plugin", A_PLUGIN_WITH_NO_PAGE)
        self.assertEqual([s.id for s in plugin.podlibre_activities()],
                         ["publish_host"])

    def test_opening_its_step_runs_it(self):
        """Said wherever a plugin is described, and there was nothing to
        open: the step answered with "needs a plugin" over the plugin."""
        import podlibre.__main__ as launcher

        self.write("upload_plugin", A_PLUGIN_WITH_NO_PAGE)
        real = self.real_window()
        launcher.load_plugins(real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        plugin, = real.plugins.loaded["upload_plugin"]

        real.open_activity("publish_host")
        self._settle()

        self.assertEqual(plugin.ran, "publish_host")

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
class TestAddingAPluginFromTheScreen(PluginTestCase):
    """Installing one was a folder you had to find and copy into by hand.

    The screen asks where it is; everything after that is this: the folder
    is copied into the user's own plugin directory, switched on, and loaded
    where it stands -- a plugin that only arrives at the next launch looks
    like one that did not arrive.
    """

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        # Where Podlibre keeps what is its own. This is what the variable is
        # for: a test must not install a plugin into the plugin folder of
        # whoever runs the suite.
        self.state = os.path.join(self.tmp, "state")
        patched = mock.patch.dict(os.environ,
                                  {"PODLIBRE_STATE_DIR": self.state})
        patched.start()
        self.addCleanup(patched.stop)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show,
                              state=os.path.join(self.tmp, "settings.json"))

    def downloaded(self, plugin_id: str = "mood_plugin", body=None) -> str:
        """A plugin somewhere else on disk, as a download is."""
        directory = os.path.join(self.tmp, "downloads", plugin_id)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "main.py"), "w",
                  encoding="utf-8") as handle:
            handle.write(textwrap.dedent(body or A_WHOLE_PLUGIN))
        return directory

    def on_the_plugins_screen(self):
        """The Plugins screen, reached with an episode open."""
        self.launcher.open_episode(self.real, self.show, self.episode.id)
        self.real.open_settings("nav.plugins")
        return self.real.current_page()

    def test_adding_one_leaves_you_on_the_screen_you_added_it_from(self):
        """With an episode open, the workflow was drawn again and its first
        step opened: the card that had just appeared was a screen away."""
        where = self.on_the_plugins_screen()
        self.launcher.add_plugin(self.real, self.downloaded())
        self.assertEqual(self.real.current_page(), where)

    def test_and_so_does_switching_one_off(self):
        self.launcher.add_plugin(self.real, self.downloaded())
        where = self.on_the_plugins_screen()
        self.launcher.switch_plugin(self.real, self.show, "mood_plugin", False)
        self.assertEqual(self.real.current_page(), where)

    def test_it_lands_in_the_users_own_plugin_folder(self):
        self.launcher.add_plugin(self.real, self.downloaded())
        self.assertTrue(os.path.isfile(os.path.join(
            self.state, "plugins", "mood_plugin", "main.py")))

    def test_and_is_switched_on_and_running(self):
        self.launcher.add_plugin(self.real, self.downloaded())
        self.assertTrue(self.real.plugins.is_enabled("mood_plugin"))
        self.assertIn("mood_plugin", self.real.plugins.loaded)
        self.assertIn("mood_plugin", self.real.pages)
        self.assertEqual(self.real.plugin_for("tag_mood"), "mood_plugin")

    def test_and_the_status_line_says_so(self):
        self.launcher.add_plugin(self.real, self.downloaded())
        self.assertEqual(self.real.status.text(),
                         i18n.t("plugins.added", name="mood_plugin"))

    def test_one_that_will_not_import_says_which_and_why(self):
        """It is installed and useless, and nothing about a step that never
        appears would have said so."""
        self.launcher.add_plugin(self.real, self.downloaded(
            "broken_plugin", "raise RuntimeError('no')\n"))
        self.assertEqual(self.real.status.text(),
                         i18n.t("plugins.added_broken", name="broken_plugin"))
        where = [where for where, _why in self.real.plugins.failures]
        self.assertTrue(any("broken_plugin" in one for one in where), where)
        self.assertTrue(self.real.errors_page.trouble())

    def test_what_is_not_a_plugin_is_refused_out_loud(self):
        from PySide6.QtWidgets import QMessageBox

        nothing = os.path.join(self.tmp, "downloads", "mood-plugin")
        os.makedirs(nothing, exist_ok=True)
        open(os.path.join(nothing, "main.py"), "w").close()
        with mock.patch.object(QMessageBox, "warning") as warned:
            self.launcher.add_plugin(self.real, nothing)
        self.assertTrue(warned.called)
        self.assertIn("identifier", warned.call_args.args[2])
        self.assertFalse(os.path.exists(
            os.path.join(self.state, "plugins", "mood-plugin")))

    def test_replacing_one_is_asked_about_first(self):
        from PySide6.QtWidgets import QMessageBox

        source = self.downloaded()
        self.launcher.add_plugin(self.real, source)
        with open(os.path.join(source, "extra.py"), "w",
                  encoding="utf-8") as handle:
            handle.write("x = 1\n")
        with mock.patch.object(
                QMessageBox, "question",
                return_value=QMessageBox.StandardButton.Cancel) as asked:
            self.launcher.add_plugin(self.real, source)
        self.assertEqual(asked.call_args.args[2],
                         i18n.t("plugins.replace", name="mood_plugin"))
        self.assertFalse(os.path.isfile(os.path.join(
            self.state, "plugins", "mood_plugin", "extra.py")))

    def test_and_replaced_when_the_answer_is_yes(self):
        from PySide6.QtWidgets import QMessageBox

        source = self.downloaded()
        self.launcher.add_plugin(self.real, source)
        with open(os.path.join(source, "extra.py"), "w",
                  encoding="utf-8") as handle:
            handle.write("x = 1\n")
        with mock.patch.object(QMessageBox, "question",
                               return_value=QMessageBox.StandardButton.Yes):
            self.launcher.add_plugin(self.real, source)
        self.assertTrue(os.path.isfile(os.path.join(
            self.state, "plugins", "mood_plugin", "extra.py")))

    def test_the_screen_offers_both_a_zip_and_a_folder(self):
        """A plugin travels as a zip and is written as a folder, and no file
        dialog offers both at once."""
        from PySide6.QtWidgets import QFileDialog

        page = self.real.plugins_page
        # Chosen nothing, each in the shape its own dialog answers in: one
        # hands back a path and a filter, the other a path.
        for button, which, nothing in (
                (page._from_zip, "getOpenFileName", ("", "")),
                (page._from_folder, "getExistingDirectory", "")):
            with mock.patch.object(QFileDialog, which,
                                   return_value=nothing) as asked:
                button.click()
            self.assertTrue(asked.called, which)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestRemovingAPluginFromTheScreen(PluginTestCase):
    """Uninstalling, which until now meant finding the folder yourself.

    Only ever one the user installed: what Podlibre ships lives inside the
    application, and a build that deleted a piece of itself could not put it
    back.
    """

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.state = os.path.join(self.tmp, "state")
        patched = mock.patch.dict(os.environ,
                                  {"PODLIBRE_STATE_DIR": self.state})
        patched.start()
        self.addCleanup(patched.stop)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show,
                              state=os.path.join(self.tmp, "settings.json"))
        self.mine = os.path.join(self.tmp, "downloads", "mood_plugin")
        os.makedirs(self.mine, exist_ok=True)
        with open(os.path.join(self.mine, "main.py"), "w",
                  encoding="utf-8") as handle:
            handle.write(textwrap.dedent(A_WHOLE_PLUGIN))
        launcher.add_plugin(self.real, self.mine)

    def remove(self, said="Yes"):
        from PySide6.QtWidgets import QMessageBox

        answer = getattr(QMessageBox.StandardButton, said)
        with mock.patch.object(QMessageBox, "question",
                               return_value=answer) as asked:
            self.launcher.remove_plugin(self.real, "mood_plugin")
        return asked

    def test_it_asks_first_and_says_what_goes(self):
        asked = self.remove("Cancel")
        self.assertEqual(asked.call_args.args[2],
                         i18n.t("plugins.remove_confirm", name="mood_plugin"))
        self.assertTrue(os.path.isdir(
            os.path.join(self.state, "plugins", "mood_plugin")))

    def test_the_folder_goes(self):
        self.remove()
        self.assertFalse(os.path.exists(
            os.path.join(self.state, "plugins", "mood_plugin")))
        self.assertNotIn("mood_plugin", self.real.plugins.found())

    def test_and_it_stops_running_rather_than_at_the_next_launch(self):
        self.remove()
        self.assertNotIn("mood_plugin", self.real.plugins.loaded)
        self.assertNotIn("mood_plugin", self.real.pages)
        self.assertIsNone(self.real.plugin_for("tag_mood"))

    def test_and_the_settings_forget_it(self):
        """An `enabled: false` left behind would switch the same plugin off
        again if it were ever installed a second time."""
        self.real.settings.plugin("mood_plugin").set("key", "secret")
        self.remove()
        self.assertIsNone(self.real.settings.plugin("mood_plugin").get("key"))
        self.assertTrue(self.real.settings.is_enabled("mood_plugin"))
        self.assertIsNone(self.real.settings.holder("tag_mood"))

    def test_the_status_line_says_so(self):
        self.remove()
        self.assertEqual(self.real.status.text(),
                         i18n.t("plugins.removed", name="mood_plugin"))

    def test_and_it_can_be_added_again_afterwards(self):
        self.remove()
        self.launcher.add_plugin(self.real, self.mine)
        self.assertIn("mood_plugin", self.real.plugins.loaded)

    def test_the_card_offers_it_for_a_plugin_the_user_installed(self):
        rows = {row["id"]: row for row in self.launcher.plugin_rows(self.real)}
        self.assertTrue(rows["mood_plugin"]["removable"])

    def test_and_not_for_one_podlibre_ships(self):
        """Switching it off is what there is for those: its folder is part
        of the application."""
        rows = {row["id"]: row for row in self.launcher.plugin_rows(self.real)}
        shipped = [row for row in rows.values() if row["id"] != "mood_plugin"]
        self.assertTrue(shipped, "no bundled plugin was found at all")
        for row in shipped:
            self.assertFalse(row["removable"], row["id"])


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestForgettingEverySetting(PluginTestCase):
    """What the Settings page's reset does to the plugins.

    Switched off is a setting like any other, so it goes with the rest -- and
    the plugin is loaded there and then, because a Plugins screen reading
    "on" over a plugin that is not running is a worse answer than the one it
    replaced.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Qt's own settings go in a folder of this test's own: the reset
        # clears them, and clearing the settings of whoever runs the suite
        # is not a thing a test may do.
        from PySide6.QtCore import QSettings

        cls.settings_dir = tempfile.mkdtemp(prefix="podlibre-qt-settings-")
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat,
                          QSettings.Scope.UserScope, cls.settings_dir)
        cls.app.setOrganizationName("PodlibreTests")
        cls.app.setApplicationName("PodlibreTests")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.settings_dir, ignore_errors=True)

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.write("mood_plugin", A_WHOLE_PLUGIN)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))

    def forget(self):
        self.launcher.forget_settings(self.real)

    def test_a_plugin_switched_off_comes_back_on(self):
        self.launcher.switch_plugin(self.real, self.show, "mood_plugin", False)
        self.forget()
        self.assertTrue(self.real.plugins.is_enabled("mood_plugin"))

    def test_and_comes_back_running_rather_than_at_the_next_launch(self):
        self.launcher.switch_plugin(self.real, self.show, "mood_plugin", False)
        self.forget()
        self.assertIn("mood_plugin", self.real.plugins.loaded)
        self.assertIn("mood_plugin", self.real.pages)
        self.assertEqual(self.real.plugin_for("tag_mood"), "mood_plugin")

    def test_one_already_on_is_left_alone(self):
        """Loaded once: a second instance would hear every event twice."""
        self.forget()
        self.assertEqual(len(self.real.plugins.loaded["mood_plugin"]), 1)

    def test_what_a_plugin_kept_for_itself_goes(self):
        """An address, a chosen model, a key: its section is in that file."""
        self.real.settings.plugin("mood_plugin").set("key", "secret")
        self.forget()
        self.assertIsNone(self.real.settings.plugin("mood_plugin").get("key"))

    def test_the_file_is_left_empty(self):
        """Switching a plugin on writes that down, so they are switched on
        before the file is cleared rather than after: otherwise a reset left
        a record of the plugins it had just brought back."""
        self.launcher.switch_plugin(self.real, self.show, "mood_plugin", False)
        self.forget()
        with open(os.path.join(self.tmp, "settings.json"),
                  encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "{}")


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestSwitchingAPluginOff(PluginTestCase):
    """Switching one off has to take effect, not just be remembered.

    A switch that is remembered and does nothing until the next launch is the
    kind of setting people stop trusting.
    """

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher
        self.launcher = launcher
        self.write("mood_plugin", A_WHOLE_PLUGIN)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))

    def switch(self, on):
        self.launcher.switch_plugin(self.real, self.show, "mood_plugin", on)

    def test_it_starts_loaded(self):
        self.assertIn("mood_plugin", self.real.plugins.loaded)

    def test_the_screens_switch_acts_on_the_show_that_is_open_now(self):
        """Not on the one that was open at launch, which is usually none:
        the plugin's fields went unregistered, and its first write failed."""
        self.real.plugins_page.switched.emit("mood_plugin", False)
        other = Show.create(os.path.join(self.tmp, "Another"), "Another")
        self.addCleanup(other.close)
        self.real.current_show = other

        self.real.plugins_page.switched.emit("mood_plugin", True)

        self.assertIsNotNone(other.catalogue.get(F.EPISODE, "mood"))

    def test_a_field_another_layer_owns_is_refused_out_loud(self):
        """It was left out without a word, so a plugin redefining `title`
        loaded, looked right, and wrote to a field that was never its own."""
        from podlibre import log

        launcher = self.launcher
        mine = F.FieldDef(key="title", target=F.EPISODE, owner="mood_plugin")
        fine = F.FieldDef(key="tempo", target=F.EPISODE, owner="mood_plugin")
        self.addCleanup(setattr, log, "LOG", log.LOG)
        log.LOG = log.Log()

        launcher._register_new_fields(self.show, [mine, fine])

        said = [line for line in log.LOG.lines() if line.level == log.ERROR]
        self.assertEqual(len(said), 1, said)
        self.assertIn("mood_plugin", said[0].said)
        self.assertIn("title", said[0].said)
        self.assertEqual(self.show.catalogue.get(F.EPISODE, "title").owner,
                         F.OWNER_ITUNES)
        self.assertIsNotNone(self.show.catalogue.get(F.EPISODE, "tempo"))

    def test_and_its_own_field_met_again_is_not_a_clash(self):
        from podlibre import log

        mine = F.FieldDef(key="tempo", target=F.EPISODE, owner="mood_plugin")
        self.launcher._register_new_fields(self.show, [mine])
        self.addCleanup(setattr, log, "LOG", log.LOG)
        log.LOG = log.Log()
        self.launcher._register_new_fields(self.show, [mine])
        self.assertEqual([line for line in log.LOG.lines()
                          if line.level == log.ERROR], [])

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

    def test_who_serves_a_step_follows_the_switch(self):
        """Decided wherever the plugins are applied rather than once at
        launch, which left the home page's strip offering a step whose plugin
        had just been switched off.

        It was the welcome screen's import button that was read here. The
        button is gone -- one place for every step of every workflow -- so
        what is read is the answer behind it.
        """
        self.assertEqual(self.real.plugin_for("import_show"), "rss_import")
        self.launcher.switch_plugin(self.real, self.show, "rss_import", False)
        self.assertIsNone(self.real.plugin_for("import_show"))
        self.launcher.switch_plugin(self.real, self.show, "rss_import", True)
        self.assertEqual(self.real.plugin_for("import_show"), "rss_import")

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
        self.write("first_plugin", self.LISTENER)
        self.write("second_plugin", self.LISTENER.replace("Counting", "Other"))
        self.real = self.real_window()
        loaded = self.load_written(into=self.real)
        self.first, self.second = loaded["first_plugin"], loaded["second_plugin"]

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


AN_ASSISTANT = '''
    from podlibre.loader import hookimpl


    class OraclePlugin:
        """Answers anything, badly."""

        @hookimpl
        def podlibre_answer(self, question):
            if question.endswith("?"):
                return f"You asked: {question}"
            return None
'''


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAPluginThatAnswers(PluginTestCase):
    """The one hook with nothing declared behind it: the field in the header
    is a command line and a question box at once, and this is what makes the
    second half of that true."""

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.write("oracle_plugin", AN_ASSISTANT)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))

    def test_the_window_can_ask_once_one_is_installed(self):
        self.assertIsNotNone(self.real.ask_the_assistant)

    def test_and_the_answer_comes_back(self):
        self.assertEqual(self.real.ask_the_assistant("how long?"),
                         "You asked: how long?")

    def test_a_question_it_will_not_take_answers_nothing(self):
        """`None` is how a plugin says "not mine"."""
        self.assertIsNone(self.real.ask_the_assistant("how long"))

    def test_with_it_switched_off_nothing_can_answer(self):
        self.launcher.switch_plugin(self.real, self.show, "oracle_plugin",
                                    False)
        self.assertIsNone(self.real.ask_the_assistant)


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
        self.launcher = launcher
        self.write("mood_plugin", A_WHOLE_PLUGIN)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        self.real.open_settings("nav.plugins")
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


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestBeingToldAnEpisodeClosed(PluginTestCase):
    """`episode_closed` was declared, routed and listened for by nobody sending.

    A plugin that is never told keeps showing the episode it was last told
    about: a transcript beside a show that is no longer open, and work started
    against an id the user has left. The base class already clears
    `self.episode_id` on this event -- it simply never arrived.
    """

    WATCHER = '''
        from podlibre.plugin import Plugin


        class WatchingPlugin(Plugin):
            name = "Watching"

            def build(self):
                self.closed = 0
                return None

            def episode_closed(self):
                self.closed += 1
    '''

    def setUp(self):
        super().setUp()
        self.real = self.real_window()
        self.plugin = self.load("watching_plugin", self.WATCHER, into=self.real)

    def open_one(self, episode_id):
        self.real.show_episode("An episode", "", [], episode_id=episode_id)

    def test_leaving_an_episode_for_the_show_closes_it(self):
        self.open_one(7)
        self.real.show_the_show("Show", "/tmp", [])

        self.assertEqual(self.plugin.closed, 1, "nobody said it closed")
        self.assertIsNone(self.plugin.episode_id)

    def test_an_empty_show_closes_it_too(self):
        self.open_one(7)
        self.real.show_no_episodes("Show")
        self.assertEqual(self.plugin.closed, 1)

    def test_opening_another_closes_the_one_before(self):
        self.open_one(7)
        self.open_one(8)
        self.assertEqual(self.plugin.closed, 1,
                         "the episode left behind was never closed")

    def test_redrawing_the_same_episode_does_not_close_it(self):
        """The workflow is redrawn whenever a plugin is switched."""
        self.open_one(7)
        self.open_one(7)
        self.assertEqual(self.plugin.closed, 0, "it was never left")

    def test_nothing_is_closed_when_nothing_was_open(self):
        self.real.show_the_show("Show", "/tmp", [])
        self.assertEqual(self.plugin.closed, 0)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestTheOrderOfLeavingAndArriving(PluginTestCase):
    """Closing the old episode must come before opening the new one.

    The other way round, the close wipes the `episode_id` just set for the
    episode now on screen, and a plugin ends up believing nothing is open while
    the user is looking at something.
    """

    DIARY = '''
        from podlibre.plugin import Plugin


        class DiaryPlugin(Plugin):
            name = "Diary"

            def build(self):
                self.diary = []
                return None

            def episode_opened(self, episode_id, values):
                self.diary.append(("opened", episode_id))

            def episode_closed(self):
                self.diary.append(("closed", None))
    '''

    def test_through_the_real_path(self):
        import podlibre.__main__ as launcher
        second = self.show.add_episode("Two")
        self.write("diary_plugin", self.DIARY)
        real = self.real_window()
        launcher.load_plugins(real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        plugin = real.plugins.loaded["diary_plugin"][0]

        launcher.open_episode(real, self.show, self.episode.id)
        launcher.open_episode(real, self.show, second.id)

        self.assertEqual(plugin.diary, [("opened", self.episode.id),
                                        ("closed", None),
                                        ("opened", second.id)])
        self.assertEqual(plugin.episode_id, second.id,
                         "the close wiped the episode that is on screen")


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestTwoPluginsForOneStep(PluginTestCase):
    """Podlibre is a workflow, so a step must be swappable between plugins.

    Installing a second plugin for a step must not break the first. Who serves
    a step was worked out twice, over two different orderings -- the workflow
    kept the last activity declared, the shell kept the last plugin loaded --
    so with two installed they disagreed: the step opened one plugin's page
    while the workflow believed the other served it, decided that one was not
    installed, and drew "needs a plugin" over a working page.
    """

    SOURCE = '''
        from podlibre.plugin import Plugin, Step


        class {cls}Plugin(Plugin):
            """Serves transcribe."""

            name = "{cls}"
            steps = [Step("transcribe", phase="transcribe")]

            def build(self):
                from PySide6.QtWidgets import QLabel
                return QLabel("{cls}")
    '''

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        for folder, cls in (("alpha_plugin", "Alpha"), ("zeta_plugin", "Zeta")):
            self.write(folder, self.SOURCE.format(cls=cls))
        self.state = os.path.join(self.tmp, "settings.json")
        # No shipped workflow holds the step these two serve, so the show
        # uses one of its own that does.
        self.show.save_workflow(W.Workflow(
            "mine", "Mine", activity_ids=("import_audio", "transcribe")))
        self.show.use_workflow("mine")
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=self.state)
        launcher.attach_show(self.real, self.show)
        launcher.open_episode(self.real, self.show, self.episode.id)

    def relaunch(self):
        """A fresh window loading the same plugins from the same settings.

        What the next launch does, which is where the choice used to be lost.
        """
        window = self.real_window()
        self.launcher.load_plugins(window, self.show, extra=[self.root],
                                   state=self.state)
        self.launcher.attach_show(window, self.show)
        return window

    def drawn(self):
        """The state the workflow draws the contested step in, or None
        when it is not drawn at all -- which no longer happens: a step
        nothing serves is drawn as `needs_plugin`."""
        import podlibre.workflow as W

        context = W.Context(self.show, self.episode.id,
                            running=self.real.running_plugins)
        rows = W.phase_progress(self.show.workflow(),
                                W.registry(self.real.plugin_activities()),
                                context, self.real.installed_plugins())
        return next((s for _p, _s, entries in rows
                     for activity, s in entries
                     if activity.id == "transcribe"), None)

    def test_with_both_installed_the_step_still_works(self):
        self.assertIsNotNone(self.drawn(),
                             "a second plugin for the step broke the first")
        self.assertIn(self.real.plugin_for("transcribe"),
                      ("alpha_plugin", "zeta_plugin"))

    def test_the_page_and_the_workflow_agree_on_who_serves_it(self):
        """They were resolved separately and could name different plugins."""
        import podlibre.workflow as W

        known = W.registry(self.real.plugin_activities())
        self.assertEqual(known["transcribe"].provides,
                         (self.real.plugin_for("transcribe"),))

    def test_switching_the_one_in_use_off_hands_it_to_the_other(self):
        """The swap: no reinstall, no ordering, no restart."""
        held = self.real.plugin_for("transcribe")
        self.launcher.switch_plugin(self.real, self.show, held, False)

        other = self.real.plugin_for("transcribe")
        self.assertIsNotNone(other, "the step lost its other plugin too")
        self.assertNotEqual(other, held)
        self.assertIsNotNone(self.drawn())

    def test_and_switching_it_back_on_takes_it_again(self):
        held = self.real.plugin_for("transcribe")
        self.launcher.switch_plugin(self.real, self.show, held, False)
        self.launcher.switch_plugin(self.real, self.show, held, True)
        self.assertEqual(self.real.plugin_for("transcribe"), held)

    def test_with_both_off_the_step_asks_for_a_plugin(self):
        for plugin_id in ("alpha_plugin", "zeta_plugin"):
            self.launcher.switch_plugin(self.real, self.show, plugin_id, False)
        self.assertEqual(self.drawn(), W.STATE_NEEDS_PLUGIN)
        self.assertIsNone(self.real.plugin_for("transcribe"))

    def test_and_says_which_plugin_it_is_waiting_for(self):
        """The choice is kept when a plugin is switched off, which is what
        lets the strip name it without importing anything."""
        held = self.real.plugin_for("transcribe")
        for plugin_id in ("alpha_plugin", "zeta_plugin"):
            self.launcher.switch_plugin(self.real, self.show, plugin_id, False)
        said = self.launcher.why_blocked(self.real, "transcribe")
        self.assertIn(W.readable(held), said)

    def test_the_choice_survives_a_relaunch(self):
        """The one thing arrival order could not do.

        Plugins load in discovery order, which is alphabetical, so the choice
        has to be written down: without that, the user switches on the plugin
        they want, restarts, and the other one has the step again.
        """
        held = self.real.plugin_for("transcribe")
        other = "alpha_plugin" if held == "zeta_plugin" else "zeta_plugin"
        self.launcher.switch_plugin(self.real, self.show, other, False)
        self.launcher.switch_plugin(self.real, self.show, other, True)
        self.assertEqual(self.real.plugin_for("transcribe"), other)

        self.assertEqual(self.relaunch().plugin_for("transcribe"), other)

    def test_and_a_relaunch_with_nobody_chosen_still_serves_the_step(self):
        """Nothing is written until somebody chooses, so a first launch with
        two plugins for one step must still open one of them."""
        fresh = self.relaunch()
        self.assertIn(fresh.plugin_for("transcribe"),
                      ("alpha_plugin", "zeta_plugin"))
        self.assertIsNotNone(self.drawn())

    def test_the_screen_names_the_plugin_serving_it(self):
        """Both cards said "provides Transcribe" and neither said which one was
        serving it, which is the only thing two of them make you ask."""
        held = self.real.plugin_for("transcribe")
        names = {row["id"]: row["name"]
                 for row in self.launcher.plugin_rows(self.real)}
        for row in self.launcher.plugin_rows(self.real):
            if row["id"] not in ("alpha_plugin", "zeta_plugin"):
                continue
            self.assertEqual(
                row["contested"],
                [f"Transcribe: served by {names[held]}"], row["id"])

    def test_and_says_when_neither_is_switched_on(self):
        for plugin_id in ("alpha_plugin", "zeta_plugin"):
            self.launcher.switch_plugin(self.real, self.show, plugin_id, False)
        rows = {row["id"]: row for row in self.launcher.plugin_rows(self.real)}
        self.assertEqual(rows["alpha_plugin"]["contested"],
                         ["Transcribe: no plugin switched on"])

    def test_and_the_card_shows_it(self):
        """The row carries the line; this is that the card puts it on screen."""
        self.real.open_settings("nav.plugins")
        self.real.show()
        self.addCleanup(self.real.hide)
        QApplication.processEvents()

        page = self.real.plugins_page
        said = " ".join(label.text() for label in page.findChildren(QLabel)
                        if label.isVisibleTo(page))
        held = self.real.plugin_for("transcribe")
        name = next(row["name"] for row in self.launcher.plugin_rows(self.real)
                    if row["id"] == held)
        self.assertIn(f"Transcribe: served by {name}", said)

    def test_a_step_only_one_plugin_offers_is_not_called_contested(self):
        """The line is for a step two of them offer. On an ordinary card it
        would be one more line saying what the card above it already says."""
        rows = {row["id"]: row for row in self.launcher.plugin_rows(self.real)}
        self.assertEqual(rows["audio_filters"]["contested"], [])


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAShowOpenedAfterTheLaunch(PluginTestCase):
    """Podlibre starts with no show open more often than not.

    A plugin's fields were registered into the show only when the plugins
    were applied -- at launch, with whatever show was open then, and on a
    switch. Open a show afterwards and it had never heard of them, so the
    first plugin to write one raised `no field 'publish_to' on show` in the
    user's face, from inside a file chooser.
    """

    SOURCE = '''
        from podlibre.plugin import Field, Plugin, Step


        class SettlerPlugin(Plugin):
            """Writes a field of its own."""

            name = "Settler"
            fields = [Field("where_to", on="show", type="text"),
                      Field("how_loud", on="episode", type="number")]
            steps = [Step("publish_host", phase="publish")]
    '''

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.write("settler_plugin", self.SOURCE)
        self.real = self.real_window()
        # The launch nobody has a show open for, which is the common one.
        launcher.load_plugins(self.real, None, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))

    def test_the_show_knows_the_plugins_fields(self):
        self.launcher.attach_show(self.real, self.show)
        for target, key in ((F.SHOW, "where_to"), (F.EPISODE, "how_loud")):
            self.assertIsNotNone(self.show.catalogue.get(target, key),
                                 f"{key} was never registered")

    def test_so_the_plugin_can_write_one(self):
        """What the user actually did: chose a folder, and was shown a
        KeyError out of the file chooser."""
        self.launcher.attach_show(self.real, self.show)
        self.show.set_show_field("where_to", "/home/somebody/upload")
        self.assertEqual(self.show.show_field("where_to"),
                         "/home/somebody/upload")

    def test_and_the_form_offers_it(self):
        """The metadata form is generated from the catalogue, so a field
        missing from the catalogue is a field with nowhere to type it."""
        self.launcher.attach_show(self.real, self.show)
        keys = {d.key for d in self.show.catalogue.for_target(F.SHOW)}
        self.assertIn("where_to", keys)

    def test_a_plugin_switched_on_later_still_reaches_the_show(self):
        self.launcher.attach_show(self.real, self.show)
        self.write("latecomer_plugin", self.SOURCE.replace(
            "SettlerPlugin", "LatecomerPlugin").replace(
            "where_to", "arrived_late").replace("Settler", "Latecomer"))
        self.launcher.switch_plugin(self.real, self.show,
                                    "latecomer_plugin", True)
        self.assertIsNotNone(self.show.catalogue.get(F.SHOW, "arrived_late"))

    def test_attaching_no_show_at_all_is_not_an_error(self):
        """Closing a show goes through the same call."""
        self.launcher.attach_show(self.real, None)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAPluginHearsThatAShowIsOpen(PluginTestCase):
    """A plugin's page is built before any show is attached.

    The publisher said "Open a podcast first" over an open podcast until an
    episode happened to be opened, because `current_info` was the only event
    that ever reached it afterwards.
    """

    SOURCE = '''
        from PySide6.QtWidgets import QLabel

        from podlibre.plugin import Plugin


        class WatchfulPlugin(Plugin):
            name = "Watchful"
            told = 0

            def build(self):
                return QLabel("Watchful")

            def show_changed(self):
                type(self).told += 1
    '''

    def test_the_page_is_told_when_one_is_attached(self):
        import podlibre.__main__ as launcher

        self.write("watchful_plugin", self.SOURCE)
        window = self.real_window()
        launcher.load_plugins(window, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        plugin, = window.plugins.loaded["watchful_plugin"]
        self.assertEqual(plugin.told, 0)
        launcher.attach_show(window, self.show)
        self.assertEqual(plugin.told, 1)


class TestThePodcastsOwnWorkflow(PluginTestCase):
    """A podcast is made as well as an episode is: describe it, work through
    its episodes, lay them out as files, publish them. It had a workflow of
    two steps that nobody could see, because the page behind the strip was
    always an episode's."""

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        launcher.attach_show(self.real, self.show)
        launcher.open_the_show(self.real, self.show)

    def rows(self) -> list:
        from PySide6.QtWidgets import QLabel, QListWidget

        page = self.real.workflow_page
        said = []
        for listing in page.findChildren(QListWidget):
            for n in range(listing.count()):
                widget = listing.itemWidget(listing.item(n))
                said.append(widget.findChildren(QLabel, "StepName")[0].text())
        return said

    def test_it_is_the_three_things_making_a_podcast_is(self):
        self.assertEqual(W.SHOW_WORKFLOW.activity_ids,
                         ("show_metadata", "episodes", "publish_show"))

    def test_opening_a_podcast_draws_it(self):
        self.assertEqual(len(self.rows()), 3, self.rows())
        self.assertEqual(self.real.workflow_page.title.text(), self.show.title)

    def test_without_going_to_it(self):
        """The strip and the page are drawn, and what opens is the work: the
        podcast's first step. Landing on the list of its steps instead
        answers a question nobody opening a podcast is asking."""
        self.assertNotEqual(self.real.current_page(), "workflow")
        self.assertEqual(self.real.current_page(), "show_details")

    def test_the_episodes_step_opens_the_list(self):
        self.real.open_settings("nav.plugins")
        self.real.open_activity("episodes")
        self.assertEqual(self.real.current_page(), "show")

    def test_the_fields_step_opens_the_form(self):
        self.real.open_activity("show_metadata")
        self.assertEqual(self.real.current_page(), "show_details")

    def test_publishing_is_a_step_of_the_podcast_not_of_an_episode(self):
        """One feed covers every episode."""
        self.assertEqual(W.builtin_registry()["publish_show"].scope,
                         W.SCOPE_SHOW)

    def test_the_command_reaches_it_with_no_episode_open(self):
        """It used to say "open an episode first", which is now untrue: the
        podcast has a workflow of its own to show."""
        self.real.registry = self.launcher.build_registry(self.real)
        commands = {c.id: c for c in self.real.registry.all()}
        self.real.open_settings("nav.plugins")
        commands["workflow.open"].run()
        self.assertEqual(self.real.current_page(), "workflow")

    def test_its_steps_tick_themselves_from_the_data(self):
        from PySide6.QtWidgets import QLabel, QListWidget

        def state_of(name):
            page = self.real.workflow_page
            for listing in page.findChildren(QListWidget):
                for n in range(listing.count()):
                    row = listing.itemWidget(listing.item(n))
                    said = row.findChildren(QLabel, "StepName")
                    if said and said[0].text() == name:
                        return row.findChildren(QLabel)[-1].text()
            return None

        title = i18n.t("activity.show_metadata.title")
        # Started rather than Ready: opening the podcast lands on this very
        # step's page, and a step you have open and have not finished is the
        # one state read from the window rather than from the show file.
        self.assertEqual(state_of(title), i18n.t("workflow.active"))
        self.show.set_show_field("description", "Short waves, long talks.")
        self.launcher.open_the_show(self.real, self.show)
        self.assertEqual(state_of(title), i18n.t("workflow.done"))


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestWhatOnePluginNeedsFromAnother(PluginTestCase):
    """The Plugins screen could say what a plugin provides and not what it
    waits for, so a plugin whose steps never start looked broken when it was
    merely alone. The four shipped audio filters were in that state for a
    whole milestone."""

    WAITER = '''
        from podlibre.plugin import Plugin, Step


        class WaiterPlugin(Plugin):
            """Waits for something."""

            name = "Waiter"
            steps = [Step("chapters", phase="enrich",
                          requires=["transcript"])]
    '''

    GIVER = '''
        from podlibre.plugin import Field, Plugin


        class GiverPlugin(Plugin):
            """Gives it."""

            name = "Giver"
            fields = [Field("transcript", on="episode", type="url")]
    '''

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.write("waiter_plugin", self.WAITER)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))

    def rows(self) -> dict:
        return {row["id"]: row for row in self.launcher.plugin_rows(self.real)}

    def test_with_nobody_to_provide_it_the_card_says_so(self):
        said, = self.rows()["waiter_plugin"]["needs"]
        self.assertIn("transcript", said)
        self.assertIn("no plugin provides it", said)

    def test_with_a_provider_the_card_names_it(self):
        self.write("giver_plugin", self.GIVER)
        self.launcher.switch_plugin(self.real, self.show, "giver_plugin", True)
        said, = self.rows()["waiter_plugin"]["needs"]
        self.assertIn("from Giver", said)

    def test_a_provider_that_is_switched_off_is_named_as_switched_off(self):
        """Which is the answer -- switch it on -- rather than a dead end."""
        self.write("giver_plugin", self.GIVER)
        self.launcher.switch_plugin(self.real, self.show, "giver_plugin", True)
        self.launcher.switch_plugin(self.real, self.show, "giver_plugin", False)
        said, = self.rows()["waiter_plugin"]["needs"]
        self.assertIn("from Giver", said)
        self.assertIn("switched off", said)

    def test_a_plugin_that_waits_for_nothing_waits_for_nothing(self):
        """`local_audio` is the start of the chain: it produces the field
        every audio step after it requires, and requires none itself."""
        self.assertEqual(self.rows()["local_audio"]["needs"], [])


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAPluginOffersAWorkflow(PluginTestCase):
    """Podlibre is organised around the workflow, and a plugin could serve
    every step of one without being able to say how they went together.

    A plugin covering a whole way of working -- record, transcribe, publish --
    left the user to assemble the steps in the editor and to guess the order.
    """

    SOURCE = '''
        from podlibre.plugin import Plugin, Step, Flow


        class SimplePlugin(Plugin):
            """A way of working, and the one step of it that is ours."""

            name = "Simple"
            steps = [Step("transcribe", phase="transcribe")]
            workflows = [Flow("simple", "Simple",
                              steps=["edit_audio", "transcribe",
                                     "metadata"])]

            def build(self):
                from PySide6.QtWidgets import QLabel
                return QLabel("Simple")
    '''

    def setUp(self):
        super().setUp()
        import podlibre.__main__ as launcher

        self.launcher = launcher
        self.write("simple_plugin", self.SOURCE)
        self.real = self.real_window()
        launcher.load_plugins(self.real, self.show, extra=[self.root],
                              state=os.path.join(self.tmp, "settings.json"))
        launcher.attach_show(self.real, self.show)

    def offered(self):
        return self.real.plugin_workflows()

    def mine(self):
        """Only this test's plugin: the bundled ones offer workflows too."""
        return [w for w in self.offered() if w.id.startswith("simple_plugin.")]

    def test_it_is_offered_beside_the_shipped_ones(self):
        ids = {w.id for w in self.show.workflows(offered=self.offered())}
        self.assertIn("simple_plugin.simple", ids)
        self.assertIn("full", ids)

    def test_its_id_carries_the_plugin_that_offers_it(self):
        """Two plugins may each offer a `simple`, and the show records an id."""
        offered, = self.mine()
        self.assertEqual(offered.id, "simple_plugin.simple")
        self.assertEqual(offered.name, "Simple")
        self.assertEqual(offered.activity_ids,
                         ("edit_audio", "transcribe", "metadata"))

    def test_it_is_offered_and_not_imposed(self):
        """Switching a plugin on must not change how a podcast is made."""
        self.assertEqual(self.show.workflow(offered=self.offered()).id, "full")

    def test_the_show_can_be_set_to_use_it(self):
        self.show.use_workflow("simple_plugin.simple", offered=self.offered())
        self.assertEqual(self.show.workflow(offered=self.offered()).id,
                         "simple_plugin.simple")

    def test_a_workflow_nobody_offers_is_still_refused(self):
        with self.assertRaises(ShowError):
            self.show.use_workflow("invented", offered=self.offered())

    def test_its_steps_are_drawn_in_the_order_it_names_them(self):
        self.show.use_workflow("simple_plugin.simple", offered=self.offered())
        context = W.Context(self.show, self.episode.id,
                            running=self.real.running_plugins)
        rows = W.progress(self.show.workflow(offered=self.offered()),
                          W.registry(self.real.plugin_activities()),
                          context, self.real.installed_plugins())
        # `edit_audio` among them: nothing serves it, so it is drawn
        # asking for a plugin rather than left out of the map.
        self.assertEqual([activity.id for activity, _state in rows],
                         ["edit_audio", "transcribe", "metadata"])

    def test_a_step_in_it_that_nothing_serves_asks_for_one(self):
        """It names `edit_audio`, which nothing provides yet. The id stays
        in the workflow -- installing an editor puts the step back where it
        was named -- and the row is drawn meanwhile, saying what it wants."""
        self.show.use_workflow("simple_plugin.simple", offered=self.offered())
        context = W.Context(self.show, self.episode.id,
                            running=self.real.running_plugins)
        states = dict((activity.id, state) for activity, state in W.progress(
            self.show.workflow(offered=self.offered()),
            W.registry(self.real.plugin_activities()),
            context, self.real.installed_plugins()))
        self.assertEqual(states["edit_audio"], W.STATE_NEEDS_PLUGIN)
        self.assertIn("transcribe", states)
        self.assertIn("edit_audio",
                      self.show.workflow(offered=self.offered()).activity_ids)

    def test_switching_the_plugin_off_takes_its_workflow_away(self):
        """And the show falls back rather than being left with no way of
        working. The id stays recorded, so switching it on brings it back."""
        self.show.use_workflow("simple_plugin.simple", offered=self.offered())
        self.launcher.switch_plugin(self.real, self.show, "simple_plugin",
                                    False)
        self.assertEqual(self.mine(), [])
        self.assertEqual(self.show.workflow(offered=self.offered()).id, "full")

        self.launcher.switch_plugin(self.real, self.show, "simple_plugin", True)
        self.assertEqual(self.show.workflow(offered=self.offered()).id,
                         "simple_plugin.simple")

    def test_the_editor_lists_it_and_what_is_chosen_reaches_the_show(self):
        """The wiring, end to end: the screen is filled with what the plugins
        offer, and what the user picks is what the show records."""
        from PySide6.QtCore import Qt

        self.launcher.add_workflow_editor(self.real, lambda: self.show)
        self.real.show_page("workflow_editor")
        QApplication.processEvents()

        screen = self.real.pages["workflow_editor"]
        listed = [screen._chooser.item(n).data(Qt.ItemDataRole.UserRole)
                  for n in range(screen._chooser.count())]
        self.assertIn("simple_plugin.simple", listed)

        screen.workflow_chosen.emit("simple_plugin.simple")
        self.assertEqual(self.show.workflow(offered=self.offered()).id,
                         "simple_plugin.simple")

    def test_a_plugin_offering_none_offers_none(self):
        """The hook returning nothing is the normal case."""
        self.assertEqual(
            [w for w in self.offered() if w.id.startswith("audio_filters")], [])

    def test_two_plugins_may_each_offer_one(self):
        """The bundled publisher offers its own, and both are listed."""
        ids = {w.id for w in self.offered()}
        self.assertIn("simple_plugin.simple", ids)
        self.assertIn("local_publish.minimal", ids)


class TestEveryShippedStepCanBeDone(unittest.TestCase):
    """A shipped workflow holds only steps the shell or a bundled plugin
    serves: with transcription, editing, music and chapters in it, a new
    show opened on a strip of steps nobody could do."""

    def test_no_shipped_workflow_holds_a_step_nothing_bundled_serves(self):
        from podlibre import loader, paths

        served = set()
        for plugin_id, directory in loader.discover(paths.PLUGINS).items():
            served |= set(loader.describe(plugin_id, directory)["steps"])
        self.assertTrue(served, "no bundled plugin found: this proves nothing")
        known = W.builtin_registry()
        for flow in W.BUILTIN_WORKFLOWS:
            unserved = [activity.id for activity in flow.resolve(known)
                        if not activity.shell and activity.id not in served]
            self.assertEqual(unserved, [], flow.id)
