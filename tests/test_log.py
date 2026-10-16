"""Tests for :mod:`podlibre.log` — what the application has said.

No window and no Qt: the log is a list that a panel happens to draw, and it
is written to from threads that may not touch a widget.

    python -m unittest discover -s tests
"""
import logging
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import log as L                             # noqa: E402


class TestWhatItKeeps(unittest.TestCase):
    def setUp(self):
        self.log = L.Log(keep=5)

    def test_a_line_remembers_what_was_said(self):
        self.log.say("Published 3 episodes")
        line, = self.log.lines()
        self.assertEqual(line.said, "Published 3 episodes")
        self.assertEqual(line.level, L.INFO)

    def test_the_oldest_go_when_it_is_full(self):
        """A session's worth, not a lifetime's."""
        for n in range(8):
            self.log.say(f"line {n}")
        self.assertEqual([line.said for line in self.log.lines()],
                         [f"line {n}" for n in range(3, 8)])

    def test_it_counts_the_ones_it_dropped_too(self):
        """What a panel compares against to know whether to draw again."""
        for n in range(8):
            self.log.say(f"line {n}")
        self.assertEqual(self.log.count, 8)

    def test_the_text_is_what_gets_pasted_into_an_issue(self):
        self.log.say("Importing audio")
        self.log.say("That did not work", level=L.ERROR, source="local_audio")
        text = self.log.text()
        self.assertIn("Importing audio", text)
        self.assertIn("ERROR", text)
        self.assertIn("local_audio", text)
        self.assertEqual(len(text.splitlines()), 2)

    def test_a_line_says_when_it_happened(self):
        """By the clock: a log is read in the minutes after the trouble."""
        self.log.say("Exporting")
        said = str(self.log.lines()[0])
        self.assertRegex(said, r"^\d\d:\d\d:\d\d  INFO")


class TestFromSeveralThreads(unittest.TestCase):
    """A task fails on its own thread, and `logging` is called from
    wherever the caller happens to be."""

    def test_nothing_is_lost_and_nothing_raises(self):
        log = L.Log()                       # 200 lines, inside the 500 kept

        def shout(which):
            for n in range(50):
                log.say(f"{which}:{n}")

        threads = [threading.Thread(target=shout, args=(w,))
                   for w in "abcd"]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(log.lines()), 200)
        self.assertEqual(log.count, 200)

    def test_reading_it_while_it_is_written_to_gives_a_whole_list(self):
        """The panel must not be walking a deque a worker is appending to."""
        log = L.Log()
        stop = threading.Event()

        def shout():
            while not stop.is_set():
                log.say("busy")

        worker = threading.Thread(target=shout)
        worker.start()
        try:
            for _ in range(200):
                # Reading an unguarded deque while another thread appends to
                # it raises RuntimeError. This has to hand back a list.
                self.assertIsInstance(log.lines(), list)
        finally:
            stop.set()
            worker.join()
        self.assertGreater(log.count, 0, "the worker said nothing")


class TestWorkThatFailedReachesIt(unittest.TestCase):
    """The Errors panel holds what is wrong *now*: a failure drops off it as
    soon as the registry forgets the task, and the report is written
    afterwards."""

    def setUp(self):
        from podlibre.tasks import TaskRegistry

        self.mine = L.Log()
        self.was, L.LOG = L.LOG, self.mine
        self.addCleanup(setattr, L, "LOG", self.was)
        self.tasks = TaskRegistry()

    def test_a_failure_is_kept_with_what_failed(self):
        task = self.tasks.start("Fetching the feed", owner="rss_import")
        self.tasks.finish(task.id, error="The server answered 404.")
        line, = self.mine.lines()
        self.assertEqual(line.level, L.ERROR)
        self.assertEqual(line.source, "rss_import")
        self.assertIn("Fetching the feed", line.said)
        self.assertIn("404", line.said)

    def test_work_that_went_well_is_not_worth_a_line(self):
        task = self.tasks.start("Exporting", owner="local_publish")
        self.tasks.finish(task.id)
        self.assertEqual(self.mine.lines(), [])

    def test_and_a_failure_is_only_said_once(self):
        """Finishing a finished task must not say it again."""
        task = self.tasks.start("Exporting", owner="local_publish")
        self.tasks.finish(task.id, error="no disk space")
        self.tasks.finish(task.id, error="no disk space")
        self.assertEqual(len(self.mine.lines()), 1)


class TestTheLoggingModuleReachesIt(unittest.TestCase):
    """Podlibre does not use `logging`, but a plugin may and the libraries
    underneath it do -- and on a windowed build their warnings go nowhere."""

    def setUp(self):
        self.log = L.Log()
        self.handler = self.log.handler()
        self.logger = logging.getLogger("podlibre.test.somewhere")
        self.logger.addHandler(self.handler)
        self.logger.setLevel(logging.DEBUG)
        self.addCleanup(self.logger.removeHandler, self.handler)

    def test_a_message_arrives(self):
        self.logger.info("pedalboard says hello")
        line, = self.log.lines()
        self.assertEqual(line.said, "pedalboard says hello")
        self.assertEqual(line.source, "podlibre.test.somewhere")

    def test_a_warning_arrives_as_an_error(self):
        self.logger.warning("that file is odd")
        self.assertEqual(self.log.lines()[0].level, L.ERROR)

    def test_a_library_that_narrates_itself_at_debug_is_not_kept(self):
        """The root logger's level filters only what inherits it, and five
        hundred lines of connection chatter would push out the one line
        that mattered."""
        self.logger.debug("about to open a socket")
        self.assertEqual(self.log.lines(), [])

    def test_a_traceback_comes_with_it(self):
        """Half of a useful report is the traceback."""
        try:
            raise ValueError("no samplerate")
        except ValueError:
            self.logger.exception("could not read it")
        said = self.log.lines()[0].said
        self.assertIn("could not read it", said)
        self.assertIn("ValueError: no samplerate", said)
        self.assertIn("Traceback", said)


if __name__ == "__main__":
    unittest.main()
