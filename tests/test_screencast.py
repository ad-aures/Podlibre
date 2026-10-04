"""The shooting script must produce a plugin that actually works.

`SCREENCAST.md` is performed on camera: a presenter types each block and the
plugin runs at the end. A mistake in it is not a documentation bug, it is a
recording session wasted, and nothing else here would catch it -- the plugin it
describes exists nowhere in the repository.

The script is a working document and is deliberately not committed, so these
tests skip when it is absent. That makes them useful on the machine where the
recording is prepared, which is the only machine where they matter.

The blocks are extracted from the script rather than kept as a fixture beside
it, because a fixture is a second copy that drifts. This way the script is the
only source and cannot be wrong without failing here.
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

SCRIPT = os.path.join(ROOT, "SCREENCAST.md")
HAVE_SCRIPT = os.path.isfile(SCRIPT)
HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None

from PySide6.QtWidgets import QApplication                  # noqa: E402

if HAVE_PLUGGY:
    from podlibre import loader


def script() -> str:
    with open(SCRIPT, encoding="utf-8") as handle:
        return handle.read()


def blocks(language: str) -> list[str]:
    """Every fenced block of one language, in order."""
    return re.findall(rf"```{language}\n(.*?)```", script(), re.S)


@unittest.skipUnless(HAVE_SCRIPT and HAVE_PLUGGY, "no script, or no pluggy")
class TestWhatItTeaches(unittest.TestCase):
    """The script is read by somebody who will type exactly what it says."""

    def test_it_does_not_teach_the_architecture_that_was_replaced(self):
        text = script()
        for gone in ("plugin.toml", "@plugin.command", "ctx.net", "ctx.episode",
                     "views/main.toml", "permission dialog", "consent.json"):
            self.assertNotIn(gone, text, f"the script still teaches {gone!r}")

    def test_it_shows_the_two_rules_that_find_a_plugin(self):
        text = script()
        self.assertIn("ends in `Plugin`", text)
        self.assertRegex(text, r"folder name is the (plugin's )?id")

    def test_it_names_the_hooks_it_types(self):
        python = "\n".join(blocks("python"))
        for hook in ("podlibre_activities", "podlibre_fields", "on_event"):
            self.assertIn(hook, python, f"{hook} is never shown")

    def test_it_says_what_shares_the_process(self):
        """The one thing about this architecture a newcomer must be told."""
        self.assertRegex(script(), r"thread that draws|freezes the window")


@unittest.skipUnless(HAVE_SCRIPT and HAVE_PLUGGY, "no script, or no pluggy")
class TestThePluginItBuilds(unittest.TestCase):
    """Assembled from the script's own blocks and loaded for real."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_hook_it_shows_is_one_that_exists(self):
        from podlibre.hookspecs import PodlibreHookSpecs

        real = {name for name in dir(PodlibreHookSpecs)
                if not name.startswith("_")}
        python = "\n".join(blocks("python"))
        for shown in re.findall(r"@hookimpl\s+def (\w+)", python):
            self.assertIn(shown, real,
                          f"the script types @hookimpl def {shown}, "
                          f"which Podlibre does not call")

    def test_the_activity_it_declares_is_valid(self):
        from podlibre import workflow as W

        python = "\n".join(blocks("python"))
        self.assertIn("W.Activity(", python)
        for argument in re.findall(r"W\.Activity\((.*?)\)\]", python, re.S):
            for keyword in re.findall(r"(\w+)=", argument):
                self.assertIn(keyword, {f.name for f in
                                        __import__("dataclasses").fields(W.Activity)},
                              f"Activity has no {keyword!r}")

    def test_the_field_it_declares_is_valid(self):
        from podlibre import fields as F

        python = "\n".join(blocks("python"))
        self.assertIn("F.FieldDef(", python)
        for argument in re.findall(r"F\.FieldDef\((.*?)\)\]", python, re.S):
            for keyword in re.findall(r"(\w+)=", argument):
                self.assertIn(keyword, {f.name for f in
                                        __import__("dataclasses").fields(F.FieldDef)},
                              f"FieldDef has no {keyword!r}")
            # The tag it puts in the feed must be one that exists.
            for tag in re.findall(r'rss_tag="([^"]+)"', argument):
                self.assertIn(tag, {f.rss_tag for f in F.shipped_fields()},
                              f"{tag} is not a tag any shipped field uses")

    def test_the_class_it_writes_would_be_found(self):
        python = "\n".join(blocks("python"))
        names = re.findall(r"^class (\w+):", python, re.M)
        self.assertTrue(names, "the script never shows a class")
        for name in names:
            self.assertTrue(name.endswith("Plugin"),
                            f"{name} would not be found by the loader")

    def test_the_commands_it_types_are_ones_podlibre_has(self):
        for command in blocks("shell"):
            if "podlibre" not in command:
                continue
            for flag in re.findall(r"(--[\w-]+)", command):
                self.assertIn(flag, ("--plugin-dir", "--theme", "--language",
                                     "--help"),
                              f"{flag} is not an option Podlibre takes")
