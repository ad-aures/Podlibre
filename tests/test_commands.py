"""Tests for :mod:`podlibre.commands` — the registry and its search.

The matching is what is worth testing. Search that ranks badly is search nobody
uses, and the palette is the primary way to reach anything in Podlibre.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre.commands import ANYWHERE, EPISODE, SHOW, Command, Registry  # noqa: E402


def filled() -> Registry:
    registry = Registry()
    for cid, title, where, scope in (
            ("workflow.transcribe", "Transcribe automatically", "Transcription", EPISODE),
            ("workflow.correct", "Correct the transcript", "Transcription", EPISODE),
            ("show.new", "New show", "Shows", ANYWHERE),
            ("show.import", "Import from RSS", "RSS Import", ANYWHERE),
            ("tasks.stop_all", "Stop every running task", "Tasks", ANYWHERE),
            ("episode.export", "Export locally", "Export", EPISODE)):
        registry.register(cid, title, lambda: cid, where=where, scope=scope)
    return registry


class TestRegistry(unittest.TestCase):
    def test_a_command_runs_by_id(self):
        registry = Registry()
        registry.register("x.y", "Do it", lambda: "done")
        self.assertEqual(registry.run("x.y"), "done")

    def test_registering_twice_is_refused(self):
        registry = filled()
        with self.assertRaises(ValueError):
            registry.register("show.new", "Again", lambda: None)

    def test_an_unknown_command_says_so(self):
        with self.assertRaises(KeyError):
            filled().get("nope")

    def test_a_plugin_s_commands_leave_with_it(self):
        registry = filled()
        before = len(registry)
        registry.remove_where("Transcription")
        self.assertEqual(len(registry), before - 2)


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.registry = filled()

    def titles(self, query, scope=ANYWHERE):
        return [c.title for c in self.registry.search(query, scope)]

    def test_an_empty_query_offers_everything(self):
        self.assertEqual(len(self.registry.search("")), len(self.registry))

    def test_a_word_start_beats_a_word_middle(self):
        """'tra' should find Transcribe before Correct the transcript."""
        self.assertEqual(self.titles("tra")[0], "Transcribe automatically")

    def test_it_matches_in_the_middle_too(self):
        self.assertIn("Correct the transcript", self.titles("transcript"))

    def test_letters_in_order_are_enough(self):
        self.assertEqual(self.titles("xprt"), ["Export locally"])

    def test_it_searches_where_a_command_came_from(self):
        self.assertIn("Import from RSS", self.titles("rss"))

    def test_nothing_matching_returns_nothing(self):
        self.assertEqual(self.titles("zzzz"), [])

    def test_a_command_out_of_scope_is_not_offered(self):
        self.assertNotIn("Export locally", self.titles("export", scope=SHOW))
        self.assertIn("Export locally", self.titles("export", scope=EPISODE))

    def test_anywhere_commands_are_always_offered(self):
        self.assertIn("New show", self.titles("new", scope=EPISODE))


if __name__ == "__main__":
    unittest.main()
