"""The tutorial must produce a plugin that actually works.

`SCREENCAST.md` is a script to be performed on camera: a presenter types each
block and the plugin runs at the end. A mistake in it is not a documentation
bug, it is a recording session wasted, and it is the kind of mistake nothing
else here would catch -- the plugin it describes exists nowhere in the
repository.

The script is a working document and is deliberately not committed, so these
tests skip when it is absent. That makes them useful on the machine where the
recording is prepared, which is the only machine where they matter.

So this builds it. The blocks are extracted from the script itself rather than
kept as a fixture beside it, because a fixture is a second copy that drifts;
this way the script is the only source and cannot be wrong without failing.

The plugin is loaded in a real subprocess through the real supervisor, which
is what the presenter does at 8:00.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from podlibre import fields as F, i18n                     # noqa: E402
from podlibre.manifest import load as load_manifest        # noqa: E402
from podlibre.show import Show                             # noqa: E402
from podlibre.supervisor import PluginProcess              # noqa: E402

SCRIPT = os.path.join(ROOT, "SCREENCAST.md")

#: Languages that are part of the plugin rather than something to run.
WRITTEN = {"toml", "python", "po", ""}


def files_from_script(path: str) -> dict[str, str]:
    """Every file the script tells the presenter to write, assembled.

    A line like ``*Edit `plugin.toml`.*`` opens a file; the fenced blocks after
    it are appended to that file until the next such line. A ``shell`` block is
    a command to run, not content, and closes the current file.
    """
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()

    files: dict[str, list[str]] = {}
    target, fence, block = None, None, []
    for line in lines:
        opening = re.match(r"\*Edit `([^`]+)`", line)
        if opening and fence is None:
            target = opening.group(1)
            files.setdefault(target, [])
            continue

        if line.startswith("```"):
            if fence is None:
                fence = line[3:].strip()
                block = []
                if fence not in WRITTEN:
                    target = None
            else:
                if target is not None and fence in WRITTEN:
                    files[target].append("\n".join(block))
                fence, block = None, []
            continue

        if fence is not None:
            block.append(line)

    return {name: "\n\n".join(parts) + "\n"
            for name, parts in files.items() if parts}


@unittest.skipUnless(os.path.exists(SCRIPT),
                     f"{os.path.basename(SCRIPT)} is not here; it is a working "
                     f"document and is not committed")
class TestTheScriptIsPerformable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = files_from_script(SCRIPT)
        cls.where = tempfile.mkdtemp(prefix="podlibre-screencast-")
        for name, content in cls.files.items():
            destination = os.path.join(cls.where, name)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            with open(destination, "w", encoding="utf-8") as handle:
                handle.write(content)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.where, ignore_errors=True)

    def test_it_tells_the_presenter_to_write_a_whole_plugin(self):
        self.assertEqual(set(self.files),
                         {"plugin.toml", "views/main.toml", "plugin.py",
                          "locales/en.po"})

    def test_the_manifest_it_dictates_is_valid(self):
        manifest = load_manifest(self.where, bundled=False)
        self.assertEqual(manifest.id, "guests")
        self.assertEqual(manifest.permissions.names, ("files",))
        self.assertEqual([a.id for a in manifest.activities], ["guests"])
        field, = manifest.fields
        self.assertEqual((field.key, field.type, field.rss_tag),
                         ("guests", "list", "podcast:person"))

    def test_the_view_it_dictates_builds(self):
        from podlibre.ui.views import load as load_view
        manifest = load_manifest(self.where, bundled=False)
        widgets = load_view(manifest.view_path(manifest.surfaces[0]))
        self.assertEqual([w["kind"] for w in widgets],
                         ["heading", "input", "button", "list"])

    def test_every_string_the_script_uses_is_in_the_catalogue_it_dictates(self):
        """A missing one shows as `@screen.something` on camera."""
        catalogue = i18n.load(os.path.join(self.where, "locales"))
        wanted = set()
        for name in ("views/main.toml", "plugin.toml"):
            wanted.update(re.findall(r'"@([\w.]+)"', self.files[name]))
        for key in wanted:
            self.assertNotEqual(catalogue.get(key), key,
                                f"{key} is used but never translated")

    def test_the_plugin_runs_and_stores_what_it_is_given(self):
        """The whole tutorial, performed: load it, add two guests, read back."""
        catalogue = i18n.load(os.path.join(self.where, "locales"))
        manifest = load_manifest(self.where, bundled=False,
                                 translate=catalogue.get)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        show = Show.create(os.path.join(tmp, "Demo"), "Demo")
        self.addCleanup(show.close)
        show.register_fields(manifest.fields)
        episode = show.add_episode("Pilot")

        process = PluginProcess(self.where, show=show, episode_id=episode.id,
                                manifest=manifest, translate=catalogue.get,
                                python=sys.executable)
        self.addCleanup(process.stop)
        loaded = process.start()
        self.assertEqual(loaded["commands"], ["guests.add"])

        self.assertEqual(process.call("guests.add", name="Camille Roux"),
                         {"guests": ["Camille Roux"]})
        process.call("guests.add", name="René Char")
        # The presenter adds the same person twice to show it is handled.
        process.call("guests.add", name="Camille Roux")
        self.assertEqual(show.field(F.EPISODE, episode.id, "guests"),
                         ["Camille Roux", "René Char"])

    def test_the_promise_about_ctx_net_holds(self):
        """The script says the error names the missing manifest line."""
        catalogue = i18n.load(os.path.join(self.where, "locales"))
        manifest = load_manifest(self.where, bundled=False,
                                 translate=catalogue.get)
        # Beside the original, not inside it: a copy within the plugin folder
        # would be part of the plugin and would change what the other tests see.
        reaching = os.path.join(tempfile.mkdtemp(), "reaching")
        shutil.copytree(self.where, reaching)
        self.addCleanup(shutil.rmtree, os.path.dirname(reaching),
                        ignore_errors=True)
        with open(os.path.join(reaching, "plugin.py"), "a",
                  encoding="utf-8") as handle:
            handle.write('\n\n@plugin.command("guests.reach")\n'
                         'def reach(ctx):\n'
                         '    return ctx.net.get("https://example.com").status\n')

        process = PluginProcess(reaching, manifest=manifest,
                                translate=catalogue.get, python=sys.executable)
        self.addCleanup(process.stop)
        process.start()
        with self.assertRaises(Exception) as caught:
            process.call("guests.reach")
        message = str(caught.exception)
        self.assertIn("ctx.net", message)
        self.assertIn("network", message)
        self.assertIn("plugin.toml", message)


if __name__ == "__main__":
    unittest.main()
