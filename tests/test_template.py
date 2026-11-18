"""The template must be a plugin that works.

It is the thing somebody copies to start, so it is held to what the
documentation promises: Podlibre finds it by the naming convention, it declares
a step and a field through the hooks, and it has no manifest to keep in sync.

A template that does not load is worse than none -- whoever copies it spends
their first hour debugging ours rather than writing theirs.
"""
import importlib.util
import os
import re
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
from podlibre import workflow as W                          # noqa: E402
from podlibre.show import Show                              # noqa: E402
from podlibre.tasks import TaskRegistry                     # noqa: E402

if HAVE_PLUGGY:
    from podlibre import loader

TEMPLATE = os.path.join(ROOT, "plugin-template")


class Shell:
    def __init__(self, show):
        self.current_show = show
        self.tasks = TaskRegistry()
        self.said = []
        self.language = "en"

    def set_status(self, message):
        self.said.append(message)


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TemplateTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-template-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # Each test copies the template to a fresh temp directory, so the
        # module has to be forgotten between them: importlib would hand back
        # the one from the previous copy, whose locales/ no longer exists, and
        # every string would silently come back as its key.
        self.addCleanup(self._forget)
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")
        self.shell = Shell(self.show)

        # Copied under a name Python can import first, which is what the
        # instructions tell you to do and what the folder name must become: a
        # plugin directory is a package, and `plugin-template` is not an
        # identifier.
        root = os.path.join(self.tmp, "plugins")
        os.makedirs(root)
        copied = os.path.join(root, "my_plugin")
        shutil.copytree(TEMPLATE, copied,
                        ignore=shutil.ignore_patterns("__pycache__", "tests"))

        self.manager = loader.manager()
        self.failures = []
        self.instances = loader.load_one(
            self.manager, "my_plugin", copied, context=self.shell,
            report=self.failures.append)
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.instances), 1,
                         "the template should hold exactly one plugin class")
        self.plugin = self.instances[0]

        for declared in self.manager.hook.podlibre_fields():
            self.show.register_fields(declared)

    def _forget(self):
        for name in [n for n in sys.modules if n.split(".")[0] == "my_plugin"]:
            del sys.modules[name]


class TestItIsAPlugin(TemplateTestCase):
    def test_the_class_is_found_by_its_name(self):
        self.assertTrue(type(self.plugin).__name__.endswith("Plugin"))
        self.assertTrue(self.manager.is_registered(self.plugin))

    def test_it_was_handed_the_window(self):
        self.assertIs(self.plugin.window, self.shell)

    def test_it_has_no_manifest_to_keep_in_sync(self):
        for gone in ("plugin.toml", "views"):
            self.assertFalse(os.path.exists(os.path.join(TEMPLATE, gone)),
                             f"{gone} belongs to the old architecture")

    def test_it_declares_a_step(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result]
        self.assertEqual([a.id for a in declared], ["my_step"])

    def test_the_step_says_which_plugin_serves_it(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result][0]
        self.assertTrue(declared.provides, "a step nobody provides is blocked")

    def test_the_step_is_named_rather_than_left_as_its_key(self):
        declared = [a for result in self.manager.hook.podlibre_activities()
                    for a in result][0]
        self.assertTrue(declared.title)
        self.assertNotIn("my_step", declared.title)

    def test_it_declares_a_field(self):
        declared = [f for result in self.manager.hook.podlibre_fields()
                    for f in result]
        self.assertEqual([f.key for f in declared], ["my_note"])

    def test_the_field_is_readable_by_other_plugins(self):
        declared = [f for result in self.manager.hook.podlibre_fields()
                    for f in result][0]
        self.assertTrue(declared.shared)

    def test_it_has_a_page(self):
        self.assertIsNotNone(getattr(self.plugin, "page", None))


class TestItDoesSomething(TemplateTestCase):
    def test_saving_writes_the_field(self):
        self.plugin.on_event("current_info", {"id": self.episode.id})
        self.plugin.note.setText("A room with a window open")
        self.plugin.save()
        self.assertEqual(
            self.show.field(F.EPISODE, self.episode.id, "my_note"),
            "A room with a window open")

    def test_opening_an_episode_loads_what_is_there(self):
        self.show.set_field(F.EPISODE, self.episode.id, "my_note", "Earlier")
        self.plugin.on_event("current_info", {"id": self.episode.id})
        self.assertEqual(self.plugin.note.text(), "Earlier")

    def test_closing_it_lets_go(self):
        self.plugin.on_event("current_info", {"id": self.episode.id})
        self.plugin.on_event("episode_closed", {})
        self.assertIsNone(self.plugin.episode_id)

    def test_saving_with_no_episode_open_does_nothing(self):
        self.plugin.note.setText("x")
        self.plugin.save()                       # must not raise
        self.assertEqual(self.show.field(F.EPISODE, self.episode.id,
                                         "my_note"), None)

    def test_an_event_it_does_not_know_is_ignored(self):
        self.assertEqual(self.plugin.on_event("something_else", {"a": 1}),
                         {"a": 1})


class TestItsInstructions(unittest.TestCase):
    """Whoever copies this reads these before the code."""

    def test_both_files_are_there(self):
        for name in ("README.md", "AGENTS.md", "CLAUDE.md"):
            self.assertTrue(os.path.isfile(os.path.join(TEMPLATE, name)), name)

    def test_they_do_not_teach_the_architecture_that_was_replaced(self):
        for name in ("README.md", "AGENTS.md"):
            path = os.path.join(TEMPLATE, name)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for gone in ("plugin.toml", "views/main.toml", "@plugin.command",
                         "process of your own"):
                self.assertNotIn(gone, text, f"{name} still teaches {gone}")

    def test_the_assistants_file_is_the_one_assistants_look_for(self):
        # AGENTS.md is the name assistants load unasked. The other file only
        # points at it, so it holds nothing of its own to fall out of step.
        with open(os.path.join(TEMPLATE, "CLAUDE.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), "@AGENTS.md")

    def test_everything_it_says_the_base_class_has_is_there(self):
        from podlibre.plugin import Plugin
        with open(os.path.join(TEMPLATE, "AGENTS.md"), encoding="utf-8") as handle:
            named = set(re.findall(r"\bself\.(\w+)", handle.read()))
        self.assertIn("working", named)
        for name in sorted(named):
            self.assertTrue(hasattr(Plugin, name), f"Plugin has no {name}")

