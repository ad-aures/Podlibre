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

    def test_a_plugins_own_folder_can_be_pointed_at(self):
        """`podlibre --plugin-dir .` from inside one, which is what its
        author is told to run. The folders inside it were taken for the
        plugins -- `tests`, `locales` -- and the plugin itself was not."""
        mine = self.write(self.user, "greeting_plugin", self.SIMPLE)
        os.makedirs(os.path.join(mine, "tests"))
        self.assertEqual(loader.discover(self.bundled, mine),
                         {"greeting_plugin": mine})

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


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestInstallingOne(LoaderTestCase):
    """Installing a plugin was copying a folder into a directory by hand,
    which means knowing where that directory is.

    The id is the folder's name wherever the plugin comes from, because the
    id *is* the folder's name as far as the loader is concerned -- so the
    archive it arrives in has to be read for one.
    """

    def source(self, plugin_id: str = "mood_plugin") -> str:
        """A folder holding a plugin, outside the plugin directories."""
        return self.write(os.path.join(self.tmp, "downloads"), plugin_id,
                          self.SIMPLE)

    def archive(self, name: str, entries: dict) -> str:
        import zipfile

        path = os.path.join(self.tmp, name)
        with zipfile.ZipFile(path, "w") as zipped:
            for inside, body in entries.items():
                zipped.writestr(inside, textwrap.dedent(body))
        return path

    def test_a_folder_is_copied_in_under_its_own_name(self):
        plugin_id = loader.install(self.source(), self.user)
        self.assertEqual(plugin_id, "mood_plugin")
        self.assertEqual(loader.discover(self.user),
                         {"mood_plugin": os.path.join(self.user,
                                                      "mood_plugin")})

    def test_and_the_original_is_left_where_it_was(self):
        source = self.source()
        loader.install(source, self.user)
        self.assertTrue(os.path.isfile(os.path.join(source, "main.py")))

    def test_a_zip_is_named_by_the_folder_inside_it(self):
        """Which is how a plugin is zipped up, and the name that matters:
        the archive itself is called whatever the browser called it."""
        path = self.archive("Download (1).zip",
                            {"tag_plugin/main.py": self.SIMPLE})
        self.assertEqual(loader.install(path, self.user), "tag_plugin")

    def test_a_zip_of_loose_files_is_named_by_the_archive(self):
        """Somebody selected the files rather than the folder. The archive's
        own name is the only answer there is."""
        path = self.archive("notes_plugin.zip", {"main.py": self.SIMPLE})
        self.assertEqual(loader.install(path, self.user), "notes_plugin")

    def test_a_zip_of_a_whole_repository_finds_the_plugin_in_it(self):
        """What a forge hands you: `mood-plugin-main`, which Python cannot
        import, with the plugin inside it under a name it can."""
        path = self.archive("mood-plugin-main.zip", {
            "mood-plugin-main/README.md": "hi",
            "mood-plugin-main/deep_plugin/main.py": self.SIMPLE})
        self.assertEqual(loader.install(path, self.user), "deep_plugin")

    def test_a_name_python_cannot_import_is_refused(self):
        source = self.write(os.path.join(self.tmp, "downloads"),
                            "mood-plugin", self.SIMPLE)
        with self.assertRaises(loader.InstallError) as refused:
            loader.install(source, self.user)
        self.assertIn("identifier", str(refused.exception))
        self.assertEqual(loader.discover(self.user), {})

    def test_a_folder_with_no_python_in_it_is_refused(self):
        """Every `.py` in a plugin folder is imported, so a folder with none
        would sit there doing nothing."""
        path = self.archive("empty_plugin.zip",
                            {"empty_plugin/README.md": "hi"})
        with self.assertRaises(loader.InstallError):
            loader.install(path, self.user)
        self.assertEqual(os.listdir(self.user), [])

    def test_an_archive_reaching_outside_its_folder_is_refused(self):
        """Not quietly sanitised and installed: an archive with `..` in it
        is not a plugin with a mistake in it."""
        path = self.archive("evil.zip", {"../evil_plugin/main.py": "x = 1"})
        with self.assertRaises(loader.InstallError) as refused:
            loader.install(path, self.user)
        self.assertIn("outside", str(refused.exception))
        self.assertFalse(os.path.exists(
            os.path.join(self.tmp, "evil_plugin")))

    def test_one_that_is_already_there_is_not_overwritten_silently(self):
        loader.install(self.source(), self.user)
        with self.assertRaises(loader.AlreadyInstalled) as refused:
            loader.install(self.source(), self.user)
        self.assertEqual(refused.exception.plugin_id, "mood_plugin")

    def test_but_it_can_be_replaced_when_asked(self):
        """How a plugin is updated. What the old one had goes with it rather
        than mixing with the new one."""
        first = self.source()
        with open(os.path.join(first, "stale.py"), "w", encoding="utf-8") as h:
            h.write("x = 1\n")
        loader.install(first, self.user)
        os.remove(os.path.join(first, "stale.py"))
        loader.install(first, self.user, replace=True)
        self.assertEqual(loader.modules_in(
            os.path.join(self.user, "mood_plugin")), ["main.py"])

    def test_nothing_is_left_behind_whether_it_worked_or_not(self):
        """It is unpacked beside the destination and moved into place, so a
        half-copied plugin is never what the loader finds."""
        loader.install(self.source(), self.user)
        with self.assertRaises(loader.InstallError):
            loader.install(self.archive("none_plugin.zip",
                                        {"none_plugin/README.md": "hi"}),
                           self.user)
        self.assertEqual(sorted(os.listdir(self.user)), ["mood_plugin"])

    def test_and_what_is_installed_loads(self):
        loader.install(self.source(), self.user)
        loaded = loader.load_all(loader.manager(), [self.user])
        self.assertIn("mood_plugin", loaded)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestRemovingOne(LoaderTestCase):
    """Uninstalling, which was deleting a folder somebody had to find."""

    def installed(self, plugin_id: str = "mood_plugin") -> str:
        source = self.write(os.path.join(self.tmp, "downloads"), plugin_id,
                            self.SIMPLE)
        loader.install(source, self.user)
        return os.path.join(self.user, plugin_id)

    def test_the_folder_goes(self):
        directory = self.installed()
        loader.uninstall("mood_plugin", self.user)
        self.assertFalse(os.path.exists(directory))
        self.assertEqual(loader.discover(self.user), {})

    def test_one_that_is_not_there_is_said_rather_than_ignored(self):
        with self.assertRaises(loader.InstallError):
            loader.uninstall("mood_plugin", self.user)

    def test_a_name_that_is_a_path_is_refused(self):
        """It deletes a folder tree, so what it is given is held to being a
        plugin's name and nothing else."""
        for name in ("..", "../user", "mood/main.py"):
            with self.assertRaises(loader.InstallError, msg=name):
                loader.uninstall(name, self.user)

    def test_its_modules_are_forgotten_so_the_name_can_come_back(self):
        """Python hands back the module it imported the first time, so the
        same id installed again would have run the code that was deleted."""
        self.installed()
        loader.load_all(loader.manager(), [self.user])
        self.assertIn("mood_plugin.main", sys.modules)
        loader.uninstall("mood_plugin", self.user)
        self.assertNotIn("mood_plugin.main", sys.modules)

    VERSIONED = '''
        class GreetingPlugin:
            version = "{version}"
    '''

    def test_a_new_version_of_one_runs_the_new_code(self):
        """What replacing a plugin is for. Switching it off forgets its
        modules, so switching it on reads the files that just landed --
        otherwise Python hands back the module it already has and the new
        version does nothing until the next launch."""
        source = os.path.join(self.tmp, "downloads")
        self.write(source, "mood_plugin", self.VERSIONED.format(version="1.0"))
        loader.install(os.path.join(source, "mood_plugin"), self.user)
        plugins = loader.Plugins([self.user])
        plugins.load(None)
        self.assertEqual(plugins.loaded["mood_plugin"][0].version, "1.0")

        self.write(source, "mood_plugin", self.VERSIONED.format(version="2.0"))
        loader.install(os.path.join(source, "mood_plugin"), self.user,
                       replace=True)
        plugins.disable("mood_plugin")
        plugins.enable("mood_plugin", None)
        self.assertEqual(plugins.loaded["mood_plugin"][0].version, "2.0")

    def test_what_it_failed_at_goes_when_it_is_switched_off(self):
        """The Plugins screen and the Errors panel hold what is wrong *now*,
        and a plugin that is off is not doing anything wrong."""
        self.write(self.user, "broken_plugin", "raise RuntimeError('no')\n")
        plugins = loader.Plugins([self.user])
        plugins.load(None)
        self.assertTrue(plugins.failures)
        plugins.disable("broken_plugin")
        self.assertEqual(plugins.failures, [])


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


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestAPluginIsItsOwnFolder(LoaderTestCase):
    """A plugin of the user's that takes the place of a bundled one, by
    having its name.

    A folder with no `__init__.py` is a namespace package, and Python makes
    one of those from every folder of that name on the path: the user's
    plugin could import the bundled one's modules as if they were its own.
    """

    MAIN = '''
        from . import helper

        class MoodPlugin:
            who = helper.WHO
    '''

    def setUp(self):
        super().setUp()
        self.write(self.bundled, "mood_plugin", self.MAIN)
        self.write(self.bundled, "mood_plugin", "WHO = 'bundled'\n",
                   "helper.py")
        # As it is once any bundled plugin has been loaded.
        sys.path.insert(0, self.bundled)

    def loaded(self):
        failures = []
        found = loader.load_all(loader.manager(), [self.bundled, self.user],
                                report=failures.append)
        return found.get("mood_plugin", []), failures

    def test_its_helper_is_the_one_beside_it(self):
        self.write(self.user, "mood_plugin", self.MAIN)
        self.write(self.user, "mood_plugin", "WHO = 'mine'\n", "helper.py")
        (plugin,), failures = self.loaded()
        self.assertEqual(failures, [])
        self.assertEqual(plugin.who, "mine")

    def test_and_one_it_does_not_have_is_not_borrowed(self):
        self.write(self.user, "mood_plugin", self.MAIN)
        instances, failures = self.loaded()
        self.assertEqual(instances, [])
        self.assertEqual(len(failures), 1, failures)

