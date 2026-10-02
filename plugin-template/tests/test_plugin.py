"""Tests for this plugin.

Your plugin is ordinary Python with no toolkit in it, so it tests like ordinary
Python: no window, no Podlibre running, no network.

    python -m unittest discover -s tests
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

# Your plugin imports `podlibre` for the @plugin.command decorator, and a plugin
# repository does not contain Podlibre. Point at a checkout of it:
#
#     PODLIBRE=/path/to/Podlibre python -m unittest discover -s tests
#
# A sibling folder called Podlibre is found without being told.
_podlibre = os.environ.get("PODLIBRE") or os.path.join(
    os.path.dirname(HERE), "Podlibre")
if os.path.isdir(_podlibre):
    sys.path.insert(0, _podlibre)

from plugin import note_every_episode, save        # noqa: E402


class FakeEpisode:
    def __init__(self):
        self.fields = {}

    def set_field(self, key, value, episode_id=None):
        self.fields[(episode_id, key)] = value

    def field(self, key, episode_id=None):
        return self.fields.get((episode_id, key))


class FakeShow:
    def __init__(self, episodes):
        self._episodes = episodes

    def episodes(self):
        return list(self._episodes)


class FakeTask:
    def __init__(self, cancel_after=None):
        self.cancel_after = cancel_after
        self.steps = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def step(self, done, note=""):
        self.steps.append(done)

    @property
    def cancelled(self):
        return (self.cancel_after is not None
                and len(self.steps) >= self.cancel_after)


class FakeContext:
    """Stands in for what Podlibre hands your commands."""

    def __init__(self, episodes=(), cancel_after=None):
        self.show = FakeShow(episodes)
        self.episode = FakeEpisode()
        self.task_made = FakeTask(cancel_after)

    def t(self, key, **kw):
        return key

    def task(self, title, total=None):
        return self.task_made


class TestSaving(unittest.TestCase):
    def test_it_stores_what_was_typed(self):
        ctx = FakeContext()
        result = save(ctx, note="  a quiet room  ")
        self.assertEqual(result["note"], "a quiet room")

    def test_an_empty_note_is_allowed(self):
        self.assertEqual(save(FakeContext(), note="")["note"], "")

    def test_it_says_something_the_user_can_read(self):
        """A command returns its own status line, out of its own catalogue."""
        self.assertIn("message", save(FakeContext(), note="x"))


class TestTheLongOne(unittest.TestCase):
    def test_it_notes_every_episode(self):
        ctx = FakeContext(episodes=[{"id": 1, "title": "One"},
                                    {"id": 2, "title": "Two"}])
        self.assertEqual(note_every_episode(ctx, note="x")["noted"], 2)
        self.assertEqual(ctx.episode.field(key="my_note", episode_id=2), "x")

    def test_it_stops_when_the_user_says_so(self):
        """The behaviour that stops a plugin being unstoppable."""
        ctx = FakeContext(episodes=[{"id": n, "title": str(n)} for n in range(10)],
                          cancel_after=3)
        result = note_every_episode(ctx, note="x")
        self.assertEqual(result["stopped_after"], 3)
        self.assertIn("message", result)


if __name__ == "__main__":
    unittest.main()
