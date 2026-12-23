"""The packaged build must be able to start.

A one-file build is the only artefact most users will ever touch, and almost
everything that breaks one is invisible from source. Two such faults have been
real here:

* the spec's entry script was `podlibre/__main__.py`, which imports its own
  package relatively. PyInstaller runs the entry script as a top-level module
  with no parent package, so the binary died on its first import while
  `python -m podlibre` was perfectly happy;
* plugins are imported by name from a directory the loader walks, so PyInstaller
  -- which follows import statements -- sees none of them, and each has to be
  named as a hidden import or it is simply missing from the binary.

Building takes minutes, so these tests do not build. They check the two things
that made the build fail, in a second, from source.
"""
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SPEC = os.path.join(ROOT, "podlibre.spec")


def entry_scripts() -> list[str]:
    """The scripts the spec hands to Analysis()."""
    with open(SPEC, encoding="utf-8") as handle:
        text = handle.read()
    block = text[text.index("a = Analysis("):]
    block = block[:block.index("]")]
    return re.findall(r"'([^']+\.py)'", block)


class TestTheEntryScript(unittest.TestCase):
    def test_the_spec_names_exactly_one_entry_script(self):
        self.assertEqual(len(entry_scripts()), 1, entry_scripts())

    def test_it_exists(self):
        self.assertTrue(os.path.isfile(os.path.join(ROOT, entry_scripts()[0])))

    def test_it_runs_as_a_plain_script(self):
        """The way PyInstaller runs it: no package, no -m.

        This is the whole test. Running it with -m would pass against the build
        that was broken, because -m is what gives it a parent package.
        """
        script = os.path.join(ROOT, entry_scripts()[0])
        finished = subprocess.run(
            [sys.executable, script, "--help"],
            capture_output=True, text=True, timeout=120,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertEqual(finished.returncode, 0, finished.stderr)
        self.assertIn("podlibre", finished.stdout)
        self.assertNotIn("ImportError", finished.stderr)

    def test_the_package_entry_point_still_works(self):
        """`python -m podlibre` is how it is run from source, and must stay."""
        finished = subprocess.run(
            [sys.executable, "-m", "podlibre", "--help"],
            capture_output=True, text=True, timeout=120, cwd=ROOT,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertEqual(finished.returncode, 0, finished.stderr)


class TestWhatTheBundleMustCarry(unittest.TestCase):
    def spec_text(self) -> str:
        with open(SPEC, encoding="utf-8") as handle:
            return handle.read()

    def test_the_data_the_application_reads_at_startup_is_bundled(self):
        """Without these it starts with no stylesheet and raw keys on screen."""
        text = self.spec_text()
        for folder in ("locales", "themes", "plugins"):
            self.assertIn(f"present('{folder}')", text, folder)

    def test_every_bundled_plugin_module_is_named(self):
        """Plugins are imported by path, so static analysis never sees them."""
        sys.path.insert(0, ROOT)
        spec_globals = {"SPEC": SPEC, "__file__": SPEC}
        source = self.spec_text()
        helpers = source[source.index("import os"):source.index("hiddenimports = [")]
        exec(compile(helpers, SPEC, "exec"), spec_globals)       # noqa: S102

        named = set(spec_globals["plugin_modules"]())
        expected = set()
        plugins = os.path.join(ROOT, "plugins")
        for entry in sorted(os.listdir(plugins)):
            if not os.path.isdir(os.path.join(plugins, entry)) or entry.startswith("__"):
                continue
            for filename in sorted(os.listdir(os.path.join(plugins, entry))):
                if filename.endswith(".py") and not filename.startswith("__"):
                    expected.add(f"{entry}.{filename[:-3]}")
        self.assertEqual(named, expected)
        self.assertIn("local_publish.local_publish_plugin", named)
        self.assertIn("local_publish.feed", named)


class TestTheIcons(unittest.TestCase):
    """The icons are binary files in the repository, so they can rot quietly.

    Windows and macOS read them out of the executable, and neither will say
    anything useful if they are malformed -- the application simply has no
    icon. ImageMagick happily writes a plain PNG when asked for a `.icns`,
    which is how that mistake was made here, so the containers are parsed.
    """

    def test_the_vector_the_others_are_built_from_exists(self):
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "podlibre.svg")))

    def test_the_vector_is_square(self):
        """A non-square source silently distorts every size generated."""
        with open(os.path.join(ROOT, "podlibre.svg"), encoding="utf-8") as handle:
            head = handle.read(2000)
        box = re.search(r'viewBox="([\d.\s-]+)"', head)
        self.assertIsNotNone(box, "no viewBox")
        _x, _y, width, height = (float(n) for n in box.group(1).split())
        self.assertAlmostEqual(width, height, places=3)

    def test_the_containers_were_built_from_the_vector_as_it_is_now(self):
        """A logo is edited and the .ico and .icns keep the old drawing.

        Nothing else would notice: both are binary, both still parse, and the
        wrong icon only shows up on a machine nobody is testing on. This
        renders the vector again and compares it with what the container
        holds, pixel for pixel rather than byte for byte, so a different PNG
        encoder is not mistaken for a stale icon.
        """
        import importlib.util
        import struct

        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        where = os.path.join(ROOT, "tools", "make-icons.py")
        spec = importlib.util.spec_from_file_location("make_icons", where)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)

        with open(os.path.join(ROOT, "podlibre.icns"), "rb") as handle:
            raw = handle.read()
        stored = {}
        at = 8
        while at < len(raw):
            kind, length = struct.unpack(">4sI", raw[at:at + 8])
            stored[kind] = raw[at + 8:at + length]
            at += length

        for kind, size in tool.ICNS_CHUNKS[:3]:
            drawn = QImage.fromData(tool.render([size])[size], "PNG")
            held = QImage.fromData(stored[kind], "PNG")
            self.assertEqual(
                held, drawn,
                f"the {size}px icon does not match podlibre.svg -- run "
                f"tools/make-icons.py")

    def test_the_ico_is_a_well_formed_container(self):
        import struct

        with open(os.path.join(ROOT, "favicon.ico"), "rb") as handle:
            raw = handle.read()
        reserved, kind, count = struct.unpack("<HHH", raw[:6])
        self.assertEqual((reserved, kind), (0, 1))
        self.assertGreaterEqual(count, 5)

        sizes = set()
        for n in range(count):
            offset = 6 + n * 16
            (width, _h, _c, _r, _planes, bits, length,
             at) = struct.unpack("<BBBBHHII", raw[offset:offset + 16])
            self.assertEqual(bits, 32, "an entry without an alpha channel")
            self.assertLessEqual(at + length, len(raw),
                                 "an entry runs past the end of the file")
            sizes.add(width or 256)
        self.assertLessEqual({16, 32, 48, 256}, sizes)

    def test_the_icns_is_a_well_formed_container(self):
        import struct

        with open(os.path.join(ROOT, "podlibre.icns"), "rb") as handle:
            raw = handle.read()
        self.assertEqual(raw[:4], b"icns", "not an icns container")
        total, = struct.unpack(">I", raw[4:8])
        self.assertEqual(total, len(raw), "the length field does not match")

        offset, kinds = 8, []
        while offset < len(raw):
            kind = raw[offset:offset + 4]
            length, = struct.unpack(">I", raw[offset + 4:offset + 8])
            data = raw[offset + 8:offset + length]
            self.assertTrue(data.startswith(b"\x89PNG"),
                            f"{kind!r} does not hold a PNG")
            kinds.append(kind)
            offset += length
        self.assertEqual(offset, len(raw), "chunks do not fill the file")
        for required in (b"ic07", b"ic08", b"ic09", b"ic10"):
            self.assertIn(required, kinds)

    def test_the_spec_picks_the_right_one_per_platform(self):
        with open(SPEC, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("'win32': 'favicon.ico'", text)
        self.assertIn("'darwin': 'podlibre.icns'", text)

    def test_the_logo_is_bundled_so_the_about_window_can_draw_it(self):
        """The welcome page and the About window render it at run time, so a
        build without it shows an empty space where the logo should be."""
        with open(os.path.join(ROOT, "podlibre.spec"), encoding="utf-8") as handle:
            self.assertIn("present('ondine.svg')", handle.read())

    def test_the_font_is_bundled_so_the_workflow_has_its_icons(self):
        """Every step draws its glyph from PodcastFont, and the desktop has
        no icon for a transcript or a chapter list to fall back to. The
        licence has to travel with it, which is why the whole folder goes."""
        with open(SPEC, encoding="utf-8") as handle:
            self.assertIn("present('fonts')", handle.read())
        for name in ("PodcastFont.ttf", "PodcastFont.json", "OFL.txt"):
            self.assertTrue(
                os.path.isfile(os.path.join(ROOT, "fonts", name)), name)

    def test_the_vector_is_bundled_so_the_window_has_an_icon(self):
        with open(SPEC, encoding="utf-8") as handle:
            self.assertIn("present('podlibre.svg')", handle.read())

    def test_the_mark_is_bundled_so_it_can_be_drawn_as_an_icon(self):
        """Podlibre's own icon is drawn from this file at run time, in the
        theme's own ink. A build without it draws nothing where the mark
        goes, which is the quietest kind of missing."""
        with open(SPEC, encoding="utf-8") as handle:
            self.assertIn("present('bw-ico.svg')", handle.read())
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "bw-ico.svg")))


class TestNothingImportedIsExcluded(unittest.TestCase):
    """The spec leaves Qt modules out to keep the download small, and that
    list is a loaded gun pointed at the build.

    `PySide6.QtMultimedia` sat in it from when the player did its own
    playback with PortAudio. The player moved to `QMediaPlayer`, nobody
    thought about the spec, and every build from then on died on the first
    import -- which nothing running from source could notice, and which no
    test asked about until this one.
    """

    def excluded(self) -> set:
        """The modules the spec tells PyInstaller to leave out.

        Read as Python rather than matched as text: it is Python, and a
        list that moves or gains a line should not quietly stop being
        checked.
        """
        import ast

        with open(SPEC, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        found = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg != "excludes":
                    continue
                found.update(part.value for part in keyword.value.elts
                             if isinstance(part, ast.Constant))
        return found

    def imported(self) -> dict:
        """``{module: the file that imports it}`` for every Qt module
        Podlibre and its plugins import."""
        wanted = re.compile(r"(?:from|import)\s+(PySide6\.\w+)")
        found = {}
        for where in ("podlibre", "plugins"):
            for root, _directories, names in os.walk(
                    os.path.join(ROOT, where)):
                if "__pycache__" in root:
                    continue
                for name in names:
                    if not name.endswith(".py"):
                        continue
                    path = os.path.join(root, name)
                    with open(path, encoding="utf-8") as handle:
                        for module in wanted.findall(handle.read()):
                            found.setdefault(module,
                                             os.path.relpath(path, ROOT))
        return found

    def test_the_spec_excludes_nothing_the_code_imports(self):
        imported = self.imported()
        self.assertIn("PySide6.QtMultimedia", imported,
                      "the player imports it; this test is reading nothing")
        clashes = {module: where for module, where in imported.items()
                   if module in self.excluded()}
        self.assertEqual(clashes, {},
                         "the spec leaves out modules the code imports, so "
                         "the binary dies at the first import")


class TestTheMacBuild(unittest.TestCase):
    """A bare executable has no icon in Finder, opens Terminal when double-
    clicked, and as one file takes about 14 s to start on every launch."""

    def setUp(self):
        with open(SPEC, encoding="utf-8") as handle:
            self.spec = handle.read()

    def test_it_is_an_app_bundle(self):
        self.assertIn("BUNDLE(", self.spec)
        self.assertIn("name='Podlibre.app'", self.spec)

    def test_it_is_built_for_the_mac_that_builds_it(self):
        """numpy and pedalboard are not published for both architectures at
        once, so asking for both stops the build."""
        self.assertNotIn("executable['target_arch']", self.spec)

    def test_the_identifier_is_the_one_the_readme_gives(self):
        """Fixed once released, and other platforms are told to reuse it."""
        self.assertIn("bundle_identifier='org.podlibre.podlibre'", self.spec)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            self.assertIn("`org.podlibre.podlibre`", handle.read())



class TestTheWindowsBuild(unittest.TestCase):
    """Windows shows a file's name and version under Properties, and a code
    signing service refuses a file that does not carry them."""

    def setUp(self):
        with open(SPEC, encoding="utf-8") as handle:
            self.spec = handle.read()

    def test_the_file_says_what_it_is(self):
        self.assertIn("StringStruct('ProductName', 'Podlibre')", self.spec)
        self.assertIn("version=windows_properties()", self.spec)

    def test_its_version_is_the_applications_own(self):
        """Written once, in the package, or the two drift apart."""
        for field in ("ProductVersion", "FileVersion"):
            self.assertIn(f"StringStruct('{field}', __version__)", self.spec)


if __name__ == "__main__":
    unittest.main()


class TestTheDesktopEntry(unittest.TestCase):
    """What a Linux desktop reads to recognise Podlibre.

    The entry and the app id have to agree: a desktop matches a window's
    Wayland `app_id` against the entry's filename. When they disagree, the
    window cannot be matched to the launch that produced it -- no icon in the
    dock, and the launcher's cursor spins until it times out.
    """

    def setUp(self):
        self.path = os.path.join(ROOT, "org.podlibre.Podlibre.desktop")
        self.entry = {}
        with open(self.path, encoding="utf-8") as handle:
            for line in handle:
                if "=" in line and not line.startswith("["):
                    key, _, value = line.strip().partition("=")
                    self.entry[key] = value

    def test_it_is_there(self):
        self.assertTrue(os.path.exists(self.path))

    def test_its_name_is_the_app_id(self):
        from podlibre.__main__ import APP_ID

        self.assertEqual(os.path.basename(self.path), f"{APP_ID}.desktop")

    def test_the_application_announces_that_id(self):
        """Set on the QApplication, or the entry describes a window nobody
        can find."""
        with open(os.path.join(ROOT, "podlibre", "__main__.py"),
                  encoding="utf-8") as handle:
            self.assertIn("setDesktopFileName(APP_ID)", handle.read())

    def test_it_asks_for_startup_feedback_and_says_how_to_end_it(self):
        self.assertEqual(self.entry.get("StartupNotify"), "true")
        # X11 builds WM_CLASS from the application name, not the app id.
        self.assertEqual(self.entry.get("StartupWMClass"), "Podlibre")

    def test_the_required_keys_are_present(self):
        for key in ("Type", "Name", "Exec", "Icon", "Categories"):
            self.assertIn(key, self.entry, f"{key} is missing")
        self.assertEqual(self.entry["Type"], "Application")
