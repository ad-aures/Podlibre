"""Tests for the plugin host and the supervisor, with real processes.

These are the slow ones: each spawns a Python interpreter, loads a plugin into
it, and talks to it over a pipe. They are worth the second they cost, because
every claim the architecture makes about isolation is only true if this works —
a plugin that cannot freeze the window, cannot reach past the gate, and can be
killed mid-loop.

    python -m unittest discover -s tests
"""
import os
import re
import shutil
import sys
import tempfile
import textwrap
import time
import unittest
import importlib.util
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from podlibre import capabilities as C                   # noqa: E402
from podlibre import fields as F                         # noqa: E402
from podlibre.ipc import RemoteError                     # noqa: E402
from podlibre.show import Show                           # noqa: E402
from podlibre.supervisor import PluginProcess            # noqa: E402
from podlibre.tasks import TaskRegistry                  # noqa: E402

MANIFEST = """
[plugin]
id = "demo"
name = "Demo"
version = "1.0.0"
api = "1"

[permissions]
files = ["show"]
network = ["ondescourtes.fr"]
"""

CODE = '''
from podlibre import plugin

@plugin.command("demo.echo")
def echo(ctx, text="hi"):
    return text.upper()

@plugin.command("demo.boom")
def boom(ctx):
    raise ValueError("deliberately broken")

@plugin.command("demo.print_then_return")
def print_then_return(ctx):
    print("a plugin printing on stdout")
    return "survived"

@plugin.command("demo.read_show")
def read_show(ctx):
    return ctx.show.field(key="title")

@plugin.command("demo.add_episode")
def add_episode(ctx, title):
    return ctx.show.add_episode(title=title)

@plugin.command("demo.set_episode_field")
def set_episode_field(ctx, episode_id, key, value):
    ctx.episode.set_field(episode_id=episode_id, key=key, value=value)
    return ctx.episode.field(episode_id=episode_id, key=key)

@plugin.command("demo.fetch")
def fetch(ctx, url):
    return ctx.net.get(url).text

@plugin.command("demo.write_file")
def write_file(ctx, path, text):
    ctx.files.write_text(relative=path, text=text)
    return ctx.files.read_text(relative=path)

@plugin.command("demo.escape")
def escape(ctx):
    return ctx.files.read_text(relative="../../../etc/passwd")

@plugin.command("demo.reach_for_a_model")
def reach_for_a_model(ctx):
    return ctx.llm.complete("hello")

@plugin.command("demo.slow")
def slow(ctx, steps=100):
    done = 0
    with ctx.task("Working", total=steps) as t:
        for n in range(steps):
            if t.cancelled:
                return {"stopped_at": done}
            done = n + 1
            t.step(done)
    return {"stopped_at": done}

@plugin.command("demo.forever")
def forever(ctx):
    while True:
        pass
'''


class Recorder:
    def __init__(self):
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(url)
        class R:
            status_code = 200
            text = f"body of {url}"
            headers = {"content-type": "application/rss+xml"}
        return R()


class SupervisorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-sup-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

        self.plugin_dir = os.path.join(self.tmp, "demo")
        os.makedirs(self.plugin_dir)
        self.write_plugin(MANIFEST, CODE)

        self.show = Show.create(os.path.join(self.tmp, "Show"), "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.recorder = Recorder()
        self.tasks = TaskRegistry()

    def write_plugin(self, manifest: str, code: str) -> None:
        with open(os.path.join(self.plugin_dir, "plugin.toml"), "w",
                  encoding="utf-8") as f:
            f.write(manifest)
        with open(os.path.join(self.plugin_dir, "plugin.py"), "w",
                  encoding="utf-8") as f:
            f.write(textwrap.dedent(code))

    def started(self, **kw) -> PluginProcess:
        worker = PluginProcess(
            self.plugin_dir, show=self.show, tasks=self.tasks,
            gate=C.default_gate(transport=self.recorder), **kw)
        self.addCleanup(worker.stop)
        worker.start()
        return worker


class TestLoading(SupervisorTestCase):
    def test_it_starts_in_a_process_of_its_own(self):
        worker = self.started()
        self.assertTrue(worker.alive())
        self.assertNotEqual(worker.process.pid, os.getpid())

    def test_loading_reports_what_the_plugin_declared(self):
        worker = PluginProcess(self.plugin_dir, show=self.show,
                               gate=C.default_gate(transport=self.recorder))
        self.addCleanup(worker.stop)
        found = worker.start()
        self.assertEqual(found["id"], "demo")
        self.assertIn("demo.echo", found["commands"])
        self.assertEqual(set(found["permissions"]), {"files", "network"})

    def test_a_plugin_with_no_code_says_so(self):
        os.remove(os.path.join(self.plugin_dir, "plugin.py"))
        worker = PluginProcess(self.plugin_dir, show=self.show)
        self.addCleanup(worker.stop)
        with self.assertRaises(RemoteError) as caught:
            worker.start()
        self.assertIn("plugin.py", str(caught.exception))


class TestCalling(SupervisorTestCase):
    def test_a_command_runs_and_answers(self):
        self.assertEqual(self.started().call("demo.echo", text="quiet"), "QUIET")

    def test_an_unknown_command_lists_what_there_is(self):
        with self.assertRaises(RemoteError) as caught:
            self.started().call("demo.nonexistent")
        self.assertIn("demo.echo", str(caught.exception))

    def test_a_plugin_raising_is_reported_not_fatal(self):
        worker = self.started()
        with self.assertRaises(RemoteError) as caught:
            worker.call("demo.boom")
        self.assertEqual(caught.exception.type_name, "ValueError")
        self.assertEqual(caught.exception.plugin, "demo")
        # The process survives: one bad call is not a reason to lose a plugin.
        self.assertTrue(worker.alive())
        self.assertEqual(worker.call("demo.echo", text="still here"), "STILL HERE")

    def test_a_stray_print_does_not_corrupt_the_protocol(self):
        """stdout is the wire here; a plugin author will print anyway."""
        worker = self.started()
        self.assertEqual(worker.call("demo.print_then_return"), "survived")
        self.assertIn(("log", "a plugin printing on stdout"), worker.log)


class TestReachingBackThroughTheGate(SupervisorTestCase):
    def test_it_reads_the_show_it_was_given(self):
        self.assertEqual(self.started().call("demo.read_show"), "Ondes Courtes")

    def test_it_changes_the_show_through_the_supervisor(self):
        worker = self.started()
        episode = worker.call("demo.add_episode", title="Le son du silence")
        self.assertEqual(episode["slug"], "le-son-du-silence")
        # Written by the supervisor, the one writer, not by the plugin.
        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Le son du silence"])

    def test_it_sets_a_field_and_reads_it_back(self):
        worker = self.started()
        episode = worker.call("demo.add_episode", title="Pilot")
        got = worker.call("demo.set_episode_field", episode_id=episode["id"],
                          key="summary", value="A quiet room")
        self.assertEqual(got, "A quiet room")
        self.assertEqual(self.show.field(F.EPISODE, episode["id"], "summary"),
                         "A quiet room")

    def test_the_network_call_is_made_by_the_supervisor(self):
        worker = self.started()
        body = worker.call("demo.fetch", url="https://ondescourtes.fr/feed.xml")
        self.assertEqual(body, "body of https://ondescourtes.fr/feed.xml")
        self.assertEqual(self.recorder.calls,
                         ["https://ondescourtes.fr/feed.xml"])

    def test_a_host_it_did_not_declare_never_reaches_the_transport(self):
        with self.assertRaises(RemoteError) as caught:
            self.started().call("demo.fetch", url="https://example.com/")
        self.assertEqual(caught.exception.type_name, "Denied")
        self.assertEqual(self.recorder.calls, [])

    def test_files_are_confined_on_the_supervisor_s_side(self):
        worker = self.started()
        self.assertEqual(worker.call("demo.write_file", path="notes.txt",
                                     text="hello"), "hello")
        with self.assertRaises(RemoteError) as caught:
            worker.call("demo.escape")
        self.assertEqual(caught.exception.type_name, "Denied")

    def test_a_capability_it_never_asked_for_has_no_attribute(self):
        with self.assertRaises(RemoteError) as caught:
            self.started().call("demo.reach_for_a_model")
        self.assertEqual(caught.exception.type_name, "AttributeError")
        self.assertIn("plugin.toml", str(caught.exception))


class TestTasks(SupervisorTestCase):
    def test_slow_work_appears_in_the_registry(self):
        worker = self.started()
        worker.call("demo.slow", steps=5)
        task = self.tasks.all()[-1]
        self.assertEqual(task.title, "Working")
        self.assertEqual(task.owner, "demo")
        self.assertEqual(task.done, 5)
        self.assertEqual(task.state, "done")

    def test_a_task_that_fails_says_why(self):
        self.write_plugin(MANIFEST, CODE + '''
@plugin.command("demo.fail_in_task")
def fail_in_task(ctx):
    with ctx.task("Doomed"):
        raise RuntimeError("no")
''')
        worker = self.started()
        with self.assertRaises(RemoteError):
            worker.call("demo.fail_in_task")
        task = self.tasks.all()[-1]
        self.assertEqual(task.state, "failed")
        self.assertIn("RuntimeError", task.error)


class TestKilling(SupervisorTestCase):
    def test_a_plugin_that_will_not_stop_is_killed(self):
        """The guarantee that matters: nothing a plugin does is unstoppable."""
        self.write_plugin(MANIFEST, CODE)
        worker = PluginProcess(self.plugin_dir, show=self.show, tasks=self.tasks,
                               gate=C.default_gate(transport=self.recorder))
        worker.start()
        import threading
        spinning = threading.Thread(target=lambda: self._ignore(worker),
                                    daemon=True)
        spinning.start()
        time.sleep(0.3)
        self.assertTrue(worker.alive())

        started = time.monotonic()
        worker.stop(grace=0.2)

        self.assertFalse(worker.alive())
        self.assertLess(time.monotonic() - started, 5.0,
                        "stopping a wedged plugin must not take long")

    @staticmethod
    def _ignore(worker):
        try:
            worker.call("demo.forever")
        except Exception:                      # noqa: BLE001
            pass

    def test_stopping_marks_its_unfinished_tasks_cancelled(self):
        """Stopping a plugin cancels its work; it did not fail, it was stopped."""
        worker = self.started()
        task = self.tasks.start("Left behind", owner="demo")
        worker._my_tasks.add(task.id)
        worker.stop()
        self.assertEqual(self.tasks.get(task.id).state, "cancelled")


if __name__ == "__main__":
    unittest.main()


class TestStartingTheWorker(unittest.TestCase):
    """How a worker is started, which differs between source and a bundle."""

    def test_from_source_it_runs_the_module(self):
        from podlibre.supervisor import host_command
        self.assertEqual(host_command("/usr/bin/python3", "/plugins/demo"),
                         ["/usr/bin/python3", "-m", "podlibre.host",
                          "/plugins/demo"])

    def test_frozen_it_re_runs_itself(self):
        """There is no python in a one-file build to run -m with."""
        from podlibre import supervisor
        sys.frozen = True
        self.addCleanup(lambda: delattr(sys, "frozen"))
        command = supervisor.host_command("ignored", "/plugins/demo")
        self.assertEqual(command,
                         [sys.executable, supervisor.HOST_FLAG, "/plugins/demo"])

    def test_the_entry_point_answers_that_flag(self):
        """Without this the executable would open a second window instead."""
        from podlibre import __main__ as entry
        with open(entry.__file__, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("HOST_FLAG", source)
        self.assertLess(source.index("HOST_FLAG"), source.index("QApplication("),
                        "the flag must be checked before a window is built")


class TestWhatACommandIsGiven(SupervisorTestCase):
    """A screen offers every field on it; a command takes the two it wants."""

    def test_an_argument_it_does_not_take_is_not_passed(self):
        worker = self.started()
        # `demo.echo` takes `text` only. A screen with another field on it must
        # not break it -- those two files are meant to be independent.
        self.assertEqual(
            worker.call("demo.echo", text="quiet", some_other_field="x"),
            "QUIET")

    def test_a_command_taking_kwargs_gets_everything(self):
        self.write_plugin(MANIFEST, CODE + '''
@plugin.command("demo.everything")
def everything(ctx, **kw):
    return sorted(kw)
''')
        worker = self.started()
        self.assertEqual(worker.call("demo.everything", a=1, b=2), ["a", "b"])

    def test_a_missing_required_argument_still_fails(self):
        self.write_plugin(MANIFEST, CODE + '''
@plugin.command("demo.needs_one")
def needs_one(ctx, required):
    return required
''')
        worker = self.started()
        with self.assertRaises(RemoteError):
            worker.call("demo.needs_one", wrong_name="x")


class TestWhatAPluginMayImport(unittest.TestCase):
    """A plugin runs on Podlibre's interpreter and may import what Podlibre
    depends on -- and cannot bring anything of its own.

    Pinned here because it is a promise to plugin authors that nothing in the
    code states on its own: it falls out of `python or sys.executable`, which
    is one word away from being untrue.
    """

    def test_a_plugin_runs_on_podlibres_own_interpreter(self):
        process = PluginProcess(os.path.join(ROOT, "plugins", "rss_import"),
                                bundled=True)
        self.assertEqual(process.python, sys.executable)

    def test_so_it_can_import_everything_podlibre_requires(self):
        """Not a mock: the real interpreter, importing the real requirements."""
        names = []
        for line in open(os.path.join(ROOT, "requirements.txt"),
                         encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith(("#", "-")):
                names.append(re.split(r"[><=!\[]", line)[0].strip())
        # Only the ones installed here: the later milestones' packages are in
        # the file before anything imports them.
        importable = []
        for name in names:
            module = {"PySide6": "PySide6", "faster-whisper": "faster_whisper"}.get(
                name, name.replace("-", "_"))
            if importlib.util.find_spec(module) is not None:
                importable.append(module)
        self.assertTrue(importable, "nothing from requirements.txt is installed")

        done = subprocess.run(
            [sys.executable, "-c",
             "import " + ", ".join(importable) + "; print('ok')"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(done.stdout.strip(), "ok", done.stderr)

    def test_there_is_no_per_plugin_environment_to_install_into(self):
        """The rule holds because there is nowhere for a plugin to put one."""
        plugin = os.path.join(ROOT, "plugins", "rss_import")
        for intruder in ("requirements.txt", "pyproject.toml", "setup.py",
                         "venv", ".venv"):
            self.assertFalse(
                os.path.exists(os.path.join(plugin, intruder)),
                f"a plugin with {intruder} would imply it installs something")
