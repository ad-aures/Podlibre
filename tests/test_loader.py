"""Finding plugins and registering them with pluggy.

The registration mechanism is a naming convention -- a class whose name ends in
`Plugin` -- so these tests are mostly about the edges of that: a class merely
imported into a plugin module, a plugin that will not import, a plugin that
raises in its constructor. Each of those cost a release somewhere.

Skipped entirely until pluggy is installed, so the suite says "skipped" rather
than "broken" on a checkout that has not run `pip install -r requirements.txt`.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None

from podlibre import log                                  # noqa: E402

if HAVE_PLUGGY:
    from podlibre import loader


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class LoaderTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-plugins-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(self._forget_imports)
        self.bundled = os.path.join(self.tmp, "bundled")
        self.user = os.path.join(self.tmp, "user")
        os.makedirs(self.bundled)
        os.makedirs(self.user)

    def _forget_imports(self):
        for name in [n for n in sys.modules
                     if n.split(".")[0].endswith("_plugin")]:
            del sys.modules[name]
        for entry in (self.bundled, self.user):
            while entry in sys.path:
                sys.path.remove(entry)

    def write(self, root: str, plugin_id: str, body: str,
              filename: str = "main.py") -> str:
        directory = os.path.join(root, plugin_id)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, filename), "w", encoding="utf-8") as h:
            h.write(textwrap.dedent(body))
        return directory

    SIMPLE = '''
        from podlibre.loader import hookimpl

        class GreetingPlugin:
            def __init__(self):
                self.heard = []

            @hookimpl
            def on_event(self, event_name, event_data):
                self.heard.append(event_name)
                return event_data
    '''


    SERVES = '''
        from podlibre import workflow as W
        from podlibre.loader import hookimpl

        class MoodPlugin:
            version = "2.0"

            @hookimpl
            def podlibre_activities(self):
                return [W.Activity("mood", W.SCOPE_EPISODE, "enrich",
                                   provides=("mood_plugin",))]
    '''


class TestFindingThem(LoaderTestCase):
    def test_a_directory_is_a_plugin(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        self.assertEqual(list(loader.discover(self.bundled)), ["greeting_plugin"])

    def test_the_users_copy_replaces_the_bundled_one(self):
        """The supported way to swap out stock behaviour."""
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        mine = self.write(self.user, "greeting_plugin", self.SIMPLE)
        found = loader.discover(self.bundled, self.user)
        self.assertEqual(found["greeting_plugin"], mine)

    def test_dunder_and_hidden_directories_are_not_plugins(self):
        os.makedirs(os.path.join(self.bundled, "__pycache__"))
        os.makedirs(os.path.join(self.bundled, ".git"))
        self.assertEqual(loader.discover(self.bundled), {})

    def test_a_directory_that_is_not_there_is_not_an_error(self):
        self.assertEqual(loader.discover(os.path.join(self.tmp, "nope")), {})

    def test_dunder_files_are_not_imported(self):
        directory = self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        open(os.path.join(directory, "__init__.py"), "w").close()
        self.assertEqual(loader.modules_in(directory), ["main.py"])


class TestRegisteringThem(LoaderTestCase):
    def test_a_class_ending_in_plugin_is_registered(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        pm = loader.manager()
        registered = loader.load_one(
            pm, "greeting_plugin", os.path.join(self.bundled, "greeting_plugin"))
        self.assertEqual(len(registered), 1)
        self.assertTrue(pm.is_registered(registered[0]))

    def test_a_class_not_ending_in_plugin_is_left_alone(self):
        self.write(self.bundled, "greeting_plugin", '''
            class Helper:
                pass
        ''')
        pm = loader.manager()
        self.assertEqual(loader.load_one(
            pm, "greeting_plugin",
            os.path.join(self.bundled, "greeting_plugin")), [])

    def test_a_plugin_class_merely_imported_is_not_registered_twice(self):
        """`from x import YPlugin` at the top of a module is not a declaration."""
        directory = self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        with open(os.path.join(directory, "other.py"), "w", encoding="utf-8") as h:
            h.write("from greeting_plugin.main import GreetingPlugin\n")
        pm = loader.manager()
        registered = loader.load_one(pm, "greeting_plugin", directory)
        self.assertEqual(len(registered), 1)

    def test_the_context_reaches_a_plugin_that_wants_one(self):
        self.write(self.bundled, "greeting_plugin", '''
            class GreetingPlugin:
                def __init__(self, shell):
                    self.shell = shell
        ''')
        shell = object()
        pm = loader.manager()
        registered = loader.load_one(
            pm, "greeting_plugin",
            os.path.join(self.bundled, "greeting_plugin"), context=shell)
        self.assertIs(registered[0].shell, shell)

    def test_a_plugin_that_wants_nothing_gets_nothing(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        pm = loader.manager()
        registered = loader.load_one(
            pm, "greeting_plugin",
            os.path.join(self.bundled, "greeting_plugin"), context=object())
        self.assertEqual(registered[0].heard, [])


class TestOneBrokenPluginDoesNotStopPodlibre(LoaderTestCase):
    """A missing optional dependency should cost one feature, not the app."""

    def test_a_plugin_that_will_not_import_is_reported_and_skipped(self):
        self.write(self.bundled, "broken_plugin", "import nonexistent_module\n")
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        failures = []
        pm = loader.manager()
        loaded = loader.load_all(pm, [self.bundled], report=failures.append)

        self.assertIn("greeting_plugin", loaded)
        self.assertNotIn("broken_plugin", loaded)
        self.assertEqual(len(failures), 1)
        self.assertIn("broken_plugin", str(failures[0]))

    def test_a_plugin_that_raises_in_its_constructor_is_too(self):
        self.write(self.bundled, "angry_plugin", '''
            class AngryPlugin:
                def __init__(self):
                    raise RuntimeError("no")
        ''')
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        failures = []
        loaded = loader.load_all(loader.manager(), [self.bundled],
                                 report=failures.append)
        self.assertIn("greeting_plugin", loaded)
        self.assertEqual(len(failures), 1)

    def test_the_failure_names_the_file(self):
        self.write(self.bundled, "broken_plugin", "import nonexistent_module\n")
        failures = []
        loader.load_all(loader.manager(), [self.bundled],
                        report=failures.append)
        self.assertIn("main.py", str(failures[0]))

    def test_a_disabled_plugin_is_not_loaded(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        loaded = loader.load_all(loader.manager(), [self.bundled],
                                 disabled=["greeting_plugin"])
        self.assertEqual(loaded, {})


class TestTheHooks(LoaderTestCase):
    def test_every_plugin_hears_every_event(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        self.write(self.bundled, "second_plugin", self.SIMPLE.replace(
            "GreetingPlugin", "SecondPlugin"))
        pm = loader.manager()
        loaded = loader.load_all(pm, [self.bundled])

        pm.hook.on_event(event_name="current_info", event_data={"id": 1})

        for instances in loaded.values():
            self.assertEqual(instances[0].heard, ["current_info"])

    def test_a_plugin_can_declare_workflow_steps(self):
        self.write(self.bundled, "stepping_plugin", '''
            from podlibre import workflow as W
            from podlibre.loader import hookimpl

            class SteppingPlugin:
                @hookimpl
                def podlibre_activities(self):
                    return [W.Activity("tag_mood", provides=("stepping_plugin",))]
        ''')
        pm = loader.manager()
        loader.load_all(pm, [self.bundled])
        declared = [a for result in pm.hook.podlibre_activities()
                    for a in result]
        self.assertEqual([a.id for a in declared], ["tag_mood"])

    def test_a_plugin_can_declare_fields(self):
        self.write(self.bundled, "fielding_plugin", '''
            from podlibre import fields as F
            from podlibre.loader import hookimpl

            class FieldingPlugin:
                @hookimpl
                def podlibre_fields(self):
                    return [F.FieldDef(key="mood", target=F.EPISODE,
                                       type="text", owner="fielding_plugin")]
        ''')
        pm = loader.manager()
        loader.load_all(pm, [self.bundled])
        declared = [f for result in pm.hook.podlibre_fields() for f in result]
        self.assertEqual([f.key for f in declared], ["mood"])

    def test_a_plugin_that_implements_nothing_is_still_fine(self):
        self.write(self.bundled, "quiet_plugin", '''
            class QuietPlugin:
                pass
        ''')
        pm = loader.manager()
        loader.load_all(pm, [self.bundled])
        self.assertEqual(pm.hook.on_event(event_name="x", event_data={}), [])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAFolderPythonCannotImport(LoaderTestCase):
    """A plugin folder is imported as a package, so its name must be one
    Python can import. `my-plugin` cannot be, and the hyphen is the obvious
    thing to type."""

    def test_it_is_not_discovered(self):
        self.write(self.bundled, "my-plugin", self.SIMPLE)
        self.assertEqual(loader.discover(self.bundled), {})

    def test_but_it_is_not_silently_ignored_either(self):
        self.write(self.bundled, "my-plugin", self.SIMPLE)
        refused = loader.unusable(self.bundled)
        self.assertIn("my-plugin", refused)
        self.assertIn("identifier", refused["my-plugin"])

    def test_a_name_starting_with_a_digit_is_refused_too(self):
        self.write(self.bundled, "2nd_plugin", self.SIMPLE)
        self.assertNotIn("2nd_plugin", loader.discover(self.bundled))
        self.assertIn("2nd_plugin", loader.unusable(self.bundled))

    def test_a_usable_name_is_not_complained_about(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        self.assertEqual(loader.unusable(self.bundled), {})


class TestAFailureIsSaidOnce(LoaderTestCase):
    """What would not load goes in the log, where it is discovered.

    The Plugins screen and the Errors panel both hold what is wrong *now*: a
    plugin switched off after it failed takes its own failure off both. The
    log is what is left to hand to whoever asks -- and the shell used to say
    the whole list again every time a switch was flipped.
    """

    def setUp(self):
        super().setUp()
        self.mine = log.Log()
        self.was, log.LOG = log.LOG, self.mine
        self.addCleanup(setattr, log, "LOG", self.was)

    def load_them(self):
        loader.Plugins([self.user, self.bundled]).load(context=None)
        return self.mine.lines()

    def test_a_plugin_that_will_not_import_is_in_it(self):
        self.write(self.bundled, "broken_plugin", "import not_a_real_module")
        line, = self.load_them()
        self.assertEqual(line.level, log.ERROR)
        self.assertEqual(line.source, "plugins")
        self.assertIn("broken_plugin", line.said)

    def test_and_so_is_a_folder_python_cannot_import(self):
        self.write(self.bundled, "my-plugin", self.SIMPLE)
        line, = self.load_them()
        self.assertEqual(line.level, log.ERROR)
        self.assertIn("my-plugin", line.said)

    def test_a_plugin_that_loads_is_worth_one_as_well(self):
        """It used to be worth none. Half of "it says *needs a plugin*" is
        answered by what loaded and what each one serves."""
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        line, = self.load_them()
        self.assertEqual(line.level, log.INFO)
        self.assertEqual(line.source, "plugins")
        self.assertIn("greeting_plugin", line.said)

    def test_what_a_plugin_on_the_raw_hooks_serves_is_in_it_too(self):
        """Asked through the hook, which answers for any shape. The `steps`
        attribute is the base class's, so reading that told the log a plugin
        written on the raw hooks serves nothing -- and that is the plugin
        whose line is worth reading."""
        self.write(self.bundled, "mood_plugin", self.SERVES)
        line, = self.load_them()
        self.assertIn("serves: mood", line.said)
        self.assertIn("2.0", line.said)

    def test_a_plugin_that_does_not_say_its_version_leaves_no_gap(self):
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        line, = self.load_them()
        self.assertIn("serves: nothing", line.said)
        self.assertNotIn("  ", line.said)

    def test_and_what_is_installed_but_switched_off(self):
        """From the strip, a plugin switched off looks exactly like one
        nobody has installed: the step reads *needs a plugin* either way."""
        from podlibre.settings import Settings
        self.write(self.bundled, "greeting_plugin", self.SIMPLE)
        settings = Settings(os.path.join(self.tmp, "settings.json"))
        settings.set_enabled("greeting_plugin", False)
        loader.Plugins([self.user, self.bundled],
                       settings=settings).load(context=None)
        self.assertIn("switched off: greeting_plugin",
                      [line.said for line in self.mine.lines()])
