"""A process started without standard streams must still work.

A PyInstaller build with console=False starts on Windows with sys.stdin,
sys.stdout and sys.stderr set to None. Every print() then raises, and so does the
plugin host, whose protocol is stdout. That condition only occurs in a windowed
Windows build, so these tests reproduce it the only portable way: a subprocess
that sets the streams to None itself before Podlibre gets a say.
"""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "plugins", "rss_import")
LAUNCHER = os.path.join(ROOT, "launcher.py")


def run(code: str, *, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code], input=stdin,
        capture_output=True, text=True, timeout=120, cwd=ROOT,
        env=dict(os.environ, PYTHONPATH=ROOT, QT_QPA_PLATFORM="offscreen"))


class TestWithoutStreams(unittest.TestCase):
    def test_the_plugin_host_still_answers(self):
        """The supervisor always gives the host pipes, so it must use them."""
        finished = run(
            "import sys\n"
            "sys.stdin = sys.stdout = sys.stderr = None\n"
            "from podlibre.host import main\n"
            f"sys.exit(main([{PLUGIN!r}]))\n",
            stdin=json.dumps({"id": 1, "method": "load", "params": {}}) + "\n")
        self.assertEqual(finished.returncode, 0, finished.stderr)
        answer = json.loads(finished.stdout.splitlines()[0])
        self.assertEqual(answer["result"]["id"], "rss_import")

    def test_help_still_prints_from_the_frozen_entry_point(self):
        """launcher.py is what the .exe runs, so it is the one tested here."""
        finished = run(
            "import runpy, sys\n"
            "sys.stdin = sys.stdout = sys.stderr = None\n"
            f"sys.argv = [{LAUNCHER!r}, '--help']\n"
            f"runpy.run_path({LAUNCHER!r}, run_name='__main__')\n")
        self.assertEqual(finished.returncode, 0, finished.stderr)
        self.assertIn("show folder", finished.stdout)

    def test_no_descriptor_at_all_is_not_a_crash(self):
        """Opened from the desktop, nobody is reading, and that is fine."""
        finished = run(
            "import os, sys\n"
            "os.close(1)\n"
            "sys.stdout = None\n"
            "from podlibre import streams\n"
            "streams.ensure()\n"
            "print('written somewhere harmless')\n"
            "sys.stdout.flush()\n")
        self.assertEqual(finished.returncode, 0, finished.stderr)

    def test_streams_that_exist_are_left_alone(self):
        before = sys.stdin, sys.stdout, sys.stderr
        from podlibre import streams
        streams.ensure()
        self.assertEqual((sys.stdin, sys.stdout, sys.stderr), before)


if __name__ == "__main__":
    unittest.main()
