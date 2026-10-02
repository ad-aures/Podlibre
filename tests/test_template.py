"""Tests for `plugin-template/` — the plugin other people start from.

The template is documentation that runs, and documentation that runs is the kind
that rots quietly: the API moves, nobody re-reads the example, and the first
thing a new plugin author copies is wrong. These fail when that starts.

They check the template against the *current* code — the real manifest parser,
the real view builder, the real catalogue reader — rather than against a copy of
what the rules were when it was written.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from podlibre import capabilities as C                    # noqa: E402
from podlibre import i18n                                 # noqa: E402
from podlibre.manifest import load                        # noqa: E402
from podlibre.ui import views                             # noqa: E402

TEMPLATE = os.path.join(ROOT, "plugin-template")


class TestItIsAPlugin(unittest.TestCase):
    def setUp(self):
        self.manifest = load(TEMPLATE)

    def test_the_manifest_parses(self):
        self.assertEqual(self.manifest.id, "my_plugin")
        self.assertEqual(self.manifest.api, "1")

    def test_it_declares_an_activity_a_surface_and_a_field(self):
        self.assertTrue(self.manifest.activities)
        self.assertTrue(self.manifest.surfaces)
        self.assertTrue(self.manifest.fields)

    def test_its_screen_opens_from_its_own_activity(self):
        screen = self.manifest.surfaces[0]
        self.assertEqual(screen.kind, "screen")
        self.assertIn(screen.activity, [a.id for a in self.manifest.activities])

    def test_its_view_builds_with_the_current_vocabulary(self):
        widgets = views.load(self.manifest.view_path(self.manifest.surfaces[0]))
        self.assertTrue(widgets)
        for widget in widgets:
            self.assertIn(widget["kind"], views.KINDS)

    def test_it_asks_for_no_more_than_it_uses(self):
        """A template that over-asks teaches every plugin author to over-ask."""
        with open(os.path.join(TEMPLATE, "plugin.py"), encoding="utf-8") as handle:
            code = handle.read()
        for capability, attribute in (("network", "ctx.net"),
                                      ("transcription", "ctx.transcribe"),
                                      ("audio", "ctx.audio")):
            if capability in self.manifest.permissions.names:
                self.assertIn(attribute, code,
                              f"asks for {capability} and never uses it")

    def test_this_build_can_supply_what_it_asks_for(self):
        C.default_gate().check_installable(self.manifest)

    def test_it_does_not_ask_for_what_only_bundled_plugins_may_have(self):
        self.assertFalse(self.manifest.permissions.native)


class TestItsStrings(unittest.TestCase):
    def setUp(self):
        self.manifest = load(TEMPLATE)
        self.english = i18n.load(os.path.join(TEMPLATE, "locales"), "en")

    def test_its_activity_is_named(self):
        for activity in self.manifest.activities:
            self.assertNotEqual(self.english.get(activity.title_key),
                                activity.title_key, activity.id)

    def test_every_string_the_view_asks_for_exists(self):
        widgets = views.load(self.manifest.view_path(self.manifest.surfaces[0]))
        for widget in widgets:
            for value in widget.values():
                if isinstance(value, str) and value.startswith("@"):
                    key = value[1:]
                    self.assertNotEqual(self.english.get(key), key,
                                        f"{key} is used but not translated")

    def test_the_second_language_matches_the_first(self):
        french = i18n.load(os.path.join(TEMPLATE, "locales"), "fr")
        self.assertEqual(set(french.strings), set(self.english.strings))


class TestItsOwnTests(unittest.TestCase):
    def test_they_pass(self):
        """Someone pressing 'Use this template' gets a green suite."""
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=TEMPLATE, capture_output=True, text=True,
            env=dict(os.environ, PODLIBRE=ROOT))
        self.assertEqual(result.returncode, 0,
                         f"the template's own tests fail:\n{result.stderr}")


class TestItsInstructions(unittest.TestCase):
    """The files an AI assistant reads. Wrong instructions are worse than none."""

    def setUp(self):
        with open(os.path.join(TEMPLATE, "AGENT.md"), encoding="utf-8") as handle:
            self.agent = handle.read()

    def test_both_files_are_there(self):
        for name in ("AGENT.md", "CLAUDE.md", "README.md"):
            self.assertTrue(os.path.isfile(os.path.join(TEMPLATE, name)), name)

    def test_it_lists_the_real_widget_kinds(self):
        for kind in views.KINDS:
            self.assertIn(kind, self.agent, f"{kind} is missing from AGENT.md")

    def test_it_lists_the_real_surface_kinds(self):
        from podlibre.manifest import SURFACE_KINDS
        for kind in SURFACE_KINDS:
            self.assertIn(kind, self.agent, f"{kind} is missing from AGENT.md")

    def test_it_names_the_real_field_types(self):
        from podlibre import fields as F
        for type_name in F.TYPES:
            self.assertIn(type_name, self.agent, f"{type_name} is missing")

    def test_it_names_the_current_api_version(self):
        from podlibre.manifest import API_VERSION
        self.assertIn(f'api = "{API_VERSION}"', self.agent)


if __name__ == "__main__":
    unittest.main()
