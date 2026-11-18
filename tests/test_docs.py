"""The documentation must name the things that exist, and all of them.

Not a style check. Two tables in the plugin documentation are a contract with
people writing plugins: the widget vocabulary and the capability list. Both had
drifted -- `buttons` and `group` were documented as widgets although neither was
ever built, so a plugin author following the documentation got a view that was
rejected at load with no hint as to why.

Drift in that direction is invisible: the code works, the tests pass, and only
somebody reading the documentation and believing it finds out. So the tables are
read here and compared with the real thing.
"""
import collections
import dataclasses
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from podlibre import fields as F                      # noqa: E402
from podlibre import workflow as W                    # noqa: E402

DOCS = os.path.join(ROOT, "docs")


def read(page: str) -> str:
    """A documentation page, whole."""
    with open(os.path.join(DOCS, page), encoding="utf-8") as handle:
        return handle.read()


def names_in_table(page: str, heading: str) -> set[str]:
    """Every `backticked` name in the first column of the table under *heading*.

    Stops at the next heading, so a later table on the same page is not read in
    by accident.
    """
    with open(os.path.join(DOCS, page), encoding="utf-8") as handle:
        text = handle.read()

    start = text.index(heading) + len(heading)
    rest = text[start:]
    end = rest.find("\n#")
    section = rest if end == -1 else rest[:end]

    found: set[str] = set()
    for line in section.splitlines():
        if not line.startswith("|") or line.startswith("|---"):
            continue
        first_column = line.split("|")[1]
        found.update(re.findall(r"`([^`]+)`", first_column))
    return found


def shipped_counts() -> dict:
    """How many fields each shipped layer has, keyed by the `owner` naming it.

    Two pages quote these numbers in prose and one of them was wrong. Counted
    in one place so the pages cannot be checked against two different ideas of
    what ships.
    """
    return collections.Counter(f.owner for f in F.shipped_fields())


def hook_names() -> list[str]:
    """Every hook a plugin may implement, as the hookspecs declare them.

    Two pages list them, and what counts as a hook is this rule rather than
    either page's table.
    """
    from podlibre.hookspecs import PodlibreHookSpecs

    return [name for name in dir(PodlibreHookSpecs)
            if not name.startswith("_")]


class TestTheShowFileTables(unittest.TestCase):
    """What the architecture page lists must be what a show file contains.

    A table added without a line here is invisible: the code works, the tests
    pass, and the page describing the format is quietly wrong. Three had already
    accumulated when this was written.
    """

    def documented(self) -> set[str]:
        return names_in_table("architecture/show-file.md",
                              "## The fixed part of the model")

    def real(self) -> set[str]:
        import shutil
        import tempfile
        from podlibre.show import Show

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with Show.create(os.path.join(folder, "Demo"), "Demo") as show:
            return {row[0] for row in show._db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%'")}

    def test_every_table_is_documented(self):
        missing = self.real() - self.documented()
        self.assertEqual(missing, set(),
                         f"show-file.md does not mention {sorted(missing)}")

    def test_nothing_is_documented_that_does_not_exist(self):
        invented = self.documented() - self.real()
        self.assertEqual(invented, set(),
                         f"show-file.md describes tables that are not there: "
                         f"{sorted(invented)}")


class TestTheDocumentedShortcuts(unittest.TestCase):
    """What the page lists must be what the window binds.

    A shortcut documented but not bound is the worst kind of wrong: the reader
    presses it, nothing happens, and they conclude the application is broken.
    """

    def documented(self) -> set[str]:
        return names_in_table("ux/screens.md", "### Keyboard")

    def bound(self) -> set[str]:
        import os as _os

        _os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QShortcut
        from PySide6.QtWidgets import QApplication

        from podlibre.ui.window import MainWindow

        app = QApplication.instance() or QApplication([])      # noqa: F841
        window = MainWindow()
        self.addCleanup(window.deleteLater)
        return {s.key().toString() for s in window.findChildren(QShortcut)}

    def test_everything_documented_is_bound(self):
        # The page names Ctrl+Shift+P in prose beside Ctrl+K rather than as its
        # own row, so only the first column is compared.
        missing = self.documented() - self.bound()
        self.assertEqual(missing, set(),
                         f"screens.md promises keys nothing binds: {sorted(missing)}")

    def test_everything_bound_is_documented(self):
        undocumented = self.bound() - self.documented() - {"Ctrl+Shift+P"}
        self.assertEqual(undocumented, set(),
                         f"screens.md does not mention {sorted(undocumented)}")


class TestTheWorkflowStatesAreDocumented(unittest.TestCase):
    """The six states are what the interface shows and what a plugin author
    reasons about. A state the documentation does not mention is a state nobody
    knows to expect."""

    def test_every_state_is_in_the_table(self):
        documented = names_in_table(
            "architecture/workflow.md", "## States")
        self.assertEqual(documented, set(W.STATES))

    def test_the_state_that_went_away_is_not_mentioned(self):
        """`current` was removed; documentation outliving code is the drift
        this file exists to catch."""
        page = read("architecture/workflow.md")
        self.assertNotIn("`current`", page)


class TestWhatAStepCarriesIsDocumented(unittest.TestCase):
    """What a plugin may put in a Step is its contract with the workflow. One
    missing from the page is a feature nobody knows to use."""

    def test_every_argument_of_a_step_is_shown(self):
        import inspect

        from podlibre.plugin import Step

        page = read("plugins/hooks.md")
        for name in inspect.signature(Step.__init__).parameters:
            if name in ("self", "id"):
                continue
            self.assertIn(name, page, f"Step({name}=…) is not documented")

    def test_every_argument_of_a_field_is_shown(self):
        import inspect

        from podlibre.plugin import Field

        page = read("plugins/hooks.md")
        for name in inspect.signature(Field.__init__).parameters:
            if name in ("self", "key", "label_key"):
                continue
            self.assertIn(name, page, f"Field({name}=…) is not documented")

    def test_every_argument_of_a_flow_is_shown(self):
        """A plugin can offer a whole workflow, which is no use to anybody who
        cannot find out that it can."""
        import inspect

        from podlibre.plugin import Flow

        page = read("plugins/hooks.md")
        for name in inspect.signature(Flow.__init__).parameters:
            if name in ("self", "id"):
                continue
            self.assertIn(name, page, f"Flow({name}=…) is not documented")

    def test_what_the_base_class_hands_a_plugin_is_shown(self):
        """A plugin author who does not know `working` exists writes their own
        threading, which is the whole thing this is meant to prevent."""
        page = read("plugins/hooks.md")
        for given in ("self.show", "self.episode_id", "self.t(", "self.say(",
                      "self.working(", "self.start(", "self.settings"):
            self.assertIn(given, page, f"{given} is not documented")


class TestTheDataModelIsDocumented(unittest.TestCase):
    """The question the page exists to answer: how one file holds every DTD's
    fields plus a plugin's own."""

    def setUp(self):
        self.page = read("architecture/data-model.md")

    def test_every_table_in_the_schema_is_named(self):
        import tempfile, shutil
        from podlibre.show import Show
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        show = Show.create(os.path.join(tmp, "S"), "S")
        self.addCleanup(show.close)
        tables = {row[0] for row in show._db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table in tables - {"sqlite_sequence"}:
            self.assertIn(f"`{table}`", self.page,
                          f"{table} is in the schema and not in the page")

    def test_every_field_type_is_listed(self):
        for kind in F.TYPES:
            self.assertIn(kind, self.page)

    def test_the_columns_of_the_field_tables_are_documented(self):
        for column in ("key", "target", "target_id", "type", "choices",
                       "label_key", "rss_tag", "id3_frame", "owner", "shared",
                       "stored"):
            self.assertIn(f"`{column}`", self.page)

    def test_the_three_layers_appear_with_their_real_owners(self):
        owners = {f.owner for f in F.shipped_fields()}
        for owner in owners:
            self.assertIn(owner, self.page)

    def test_the_counts_are_right(self):
        """A page quoting the counts should be wrong loudly if they change."""
        counts = shipped_counts()
        self.assertIn(f"| {counts[F.OWNER_ITUNES]} |", self.page)
        self.assertIn(f"| {counts[F.OWNER_PODCAST2]} |", self.page)

    def test_the_stored_fields_are_named(self):
        for definition in F.shipped_fields():
            if definition.stored:
                self.assertIn(f"`{definition.stored}`", self.page)


class TestTheLogoIsWhereItIsNeeded(unittest.TestCase):
    """The mark and the logo live at the root, and the site serves `docs/`.

    So the site has copies, and a copy is a thing that goes stale: the logo
    was redrawn once already. These fail the moment the two differ.
    """

    PAIRS = (("podlibre.svg", "assets/podlibre.svg"),
             ("ondine.svg", "assets/ondine.svg"))

    def test_the_copies_the_site_serves_are_the_originals(self):
        for original, copy in self.PAIRS:
            with open(os.path.join(ROOT, original), "rb") as handle:
                source = handle.read()
            with open(os.path.join(DOCS, *copy.split("/")), "rb") as handle:
                served = handle.read()
            self.assertEqual(served, source,
                             f"docs/{copy} is not {original} any more")

    def test_the_site_names_them(self):
        with open(os.path.join(ROOT, "mkdocs.yml"), encoding="utf-8") as handle:
            config = handle.read()
        self.assertIn("logo: assets/podlibre.svg", config)
        self.assertIn("favicon: assets/podlibre.svg", config)

    def test_the_front_pages_show_the_logo(self):
        """The README is the first page of this project anybody sees.

        Asked of the filename rather than of one way of writing an image:
        markdown and HTML both put it on the page, and which one the README
        uses is a matter of how big it should be."""
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            self.assertIn("ondine.svg", handle.read())
        self.assertIn("assets/ondine.svg", read("index.md"))


class TestNothingTeachesTheArchitectureThatWasReplaced(unittest.TestCase):
    """The plugin system was rewritten on pluggy and the old one deleted.

    Documentation outliving its code is the drift this file exists to catch,
    and it is the worst kind: the code works, the tests pass, and only somebody
    reading the documentation and believing it finds out. This caught the
    README teaching `plugin.toml` two commits after plugin.toml was deleted.
    """

    #: Named things that no longer exist anywhere in Podlibre.
    GONE = ("plugin.toml", "@plugin.command", "views/main.toml",
            "ctx.net", "ctx.episode", "ctx.show", "PluginRunner",
            "capability gate", "podlibre.host",
            # Claims that were true of the out-of-process design and are not
            # true now. Each one promises the reader something Podlibre no
            # longer does, which is worse than saying nothing.
            "own process", "out-of-process", "out of process",
            "the supervisor", "the plugin host", "permission gate",
            "cannot hang", "never freezes", "granted by you",
            # The header field is the Prompt, and the list under it is what
            # `CommandPalette` draws. Every page called the whole thing a
            # command palette, which is a name the interface never used.
            "command palette",
            # The transcription page still promised one of these after the
            # design that had them was deleted: a model that wedges can be
            # killed from outside only if it is not in this process, and it
            # is. A thread is not a process and no page may say otherwise.
            "worker process",
            # The feed importer was written, taken out, and brought back as a
            # bundled plugin. Four pages said it was missing, and a page
            # saying a feature is absent while it ships is the kind of drift
            # a reader cannot tell from a bug.
            "Written, taken out", "RSS feed is not here",
            "importer was taken out", "nothing bundled does it",
            # A step nothing can serve was hidden, and is drawn faded
            # again. Four pages and the README still said it was hidden,
            # which told the reader the strip in front of them was broken.
            "drawn nowhere", "is not drawn", "drawn at all")

    def pages(self):
        for root, _directories, names in os.walk(DOCS):
            for name in names:
                if name.endswith(".md"):
                    yield os.path.join(root, name)

    def flat(self, path) -> str:
        """One line, because a phrase of several words is otherwise only
        caught when the wrap column happens not to fall inside it."""
        with open(path, encoding="utf-8") as handle:
            return " ".join(handle.read().split())

    def test_no_page_mentions_what_was_removed(self):
        for path in self.pages():
            text = self.flat(path)
            for gone in self.GONE:
                self.assertNotIn(
                    gone, text,
                    f"{os.path.relpath(path, ROOT)} still teaches {gone!r}")

    def test_the_readme_does_not_either(self):
        text = self.flat(os.path.join(ROOT, "README.md"))
        for gone in self.GONE:
            self.assertNotIn(gone, text, f"README.md still teaches {gone!r}")

    def test_the_pages_the_nav_lists_all_exist(self):
        """A page removed without its nav entry breaks the site, not the suite."""
        with open(os.path.join(ROOT, "mkdocs.yml"), encoding="utf-8") as handle:
            nav = handle.read()
        for page in re.findall(r": ([\w/-]+\.md)$", nav, re.M):
            self.assertTrue(os.path.isfile(os.path.join(DOCS, page)),
                            f"mkdocs.yml lists {page}, which is not there")

    def test_the_hooks_page_names_every_hook(self):
        text = read("plugins/hooks.md")
        for name in hook_names():
            self.assertIn(name, text, f"{name} is a hook and is not in the page")


class TestTheAudioPageMatchesTheCode(unittest.TestCase):
    """The defaults are quoted on the page, and a default that drifts from
    what it says is worse than one that is undocumented: a reader who checks
    will believe it."""

    def setUp(self):
        # The page sets numbers with a typographic minus, which is right for
        # prose and not what a float formats as.
        self.page = read("architecture/audio.md").replace("\u2212", "-")

    def test_the_loudness_target_is_the_one_the_code_uses(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, "plugins"))
        try:
            from audio_filters import filters
        except ImportError:
            self.skipTest("pedalboard is not installed")
        self.assertIn(f"{filters.TARGET_LUFS:.0f} LUFS", self.page)
        self.assertIn(f"{filters.CEILING_DBFS:.0f} dBFS", self.page)

    def test_the_gate_threshold_is_too(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, "plugins"))
        try:
            from audio_filters import filters
        except ImportError:
            self.skipTest("pedalboard is not installed")
        self.assertIn(f"{filters.GATE_DB:.0f} dB", self.page)

    def test_every_suffix_the_plugin_writes_is_described(self):
        """Not skipped when the import fails: the plugin's own module needs
        no audio library, so a failure here is a name that has gone -- which
        is the drift this file exists to catch, and a skip would hide it."""
        import sys
        sys.path.insert(0, os.path.join(ROOT, "plugins"))
        from audio_filters.audio_filters_plugin import ALONE, TOGETHER

        for suffix in (*ALONE.values(), TOGETHER):
            # The suffix is what a user sees in their folder.
            self.assertIn(suffix, self.page, f"{suffix} files are undocumented")


class TestEveryEventIsReal(unittest.TestCase):
    """An event that nobody sends is a promise the code does not keep.

    `episode_closed` was declared in the hookspec, routed by the base class,
    documented on two pages and overridden in the template -- and emitted by
    nobody, for as long as it had existed. `update_time_cursor` was worse: it
    was named in the same docstring with no sender *and* no listener anywhere.

    The four typed hooks were already guarded against drift. This is the one
    hook that is not typed, and it carries nearly all the traffic, so nothing
    but these checks can tell a real event name from a sentence somebody wrote.
    """

    @classmethod
    def setUpClass(cls):
        """Read the package once, not once per test: the source cannot change
        between them, and this was 23 files read five times over."""
        from podlibre.hookspecs import EVENTS

        cls.events = EVENTS
        shell = []
        for folder, _dirs, files in os.walk(os.path.join(ROOT, "podlibre")):
            if "__pycache__" in folder:
                continue
            for name in sorted(files):
                if name.endswith(".py"):
                    with open(os.path.join(folder, name), encoding="utf-8") as h:
                        shell.append(h.read())
        source = "".join(shell)
        cls.emitted = set(re.findall(r'emit_event\(\s*"([a-z_]+)"', source))
        with open(os.path.join(ROOT, "podlibre", "plugin.py"),
                  encoding="utf-8") as handle:
            cls.handled = set(
                re.findall(r'event_name == "([a-z_]+)"', handle.read()))

    def sent(self) -> set:
        return self.emitted

    def routed(self) -> set:
        return self.handled

    def test_every_event_has_something_that_sends_it(self):
        for name in self.events:
            self.assertIn(name, self.sent(),
                          f"{name} is in EVENTS and nothing emits it")

    def test_every_event_reaches_a_method_on_the_base_class(self):
        for name in self.events:
            self.assertIn(name, self.routed(),
                          f"{name} is in EVENTS and the base class drops it")

    def test_nothing_is_sent_that_is_not_an_event(self):
        for name in self.sent():
            self.assertIn(name, self.events,
                          f"{name} is emitted and is not in EVENTS")

    def test_nothing_is_routed_that_is_not_an_event(self):
        for name in self.routed():
            self.assertIn(name, self.events,
                          f"{name} is routed and is not in EVENTS")

    def test_the_page_names_them_all(self):
        page = read("plugins/hooks.md")
        for name in self.events:
            # assertTrue, not assertIn: the failure message for a missing
            # substring prints the whole page, which buries the one word.
            self.assertTrue(name in page,
                            f"{name} is an event and is not documented")


class TestTheShowFileCountsItsLayers(unittest.TestCase):
    """Both pages quote how many fields each shipped layer has.

    `data-model.md` was already checked and `show-file.md` was not, so the two
    pages disagreed with each other and one of them with the code: it claimed
    thirteen Podcasting 2.0 fields against the eleven that exist. A number in
    prose is the easiest thing in a document to leave behind, and the hardest
    for a reader to doubt.
    """

    #: `owner`, as the code spells it, against how the page names that layer.
    LAYERS = {F.OWNER_ITUNES: "The iTunes podcast DTD",
              F.OWNER_PODCAST2: "Podcasting 2.0"}

    def test_the_show_file_page_has_them_right(self):
        page = read("architecture/show-file.md")
        counts = shipped_counts()
        self.assertEqual(set(counts), set(self.LAYERS),
                         "a shipped layer arrived or went away")
        for owner, named in self.LAYERS.items():
            # assertTrue, not assertIn: a missing substring prints the whole
            # page, which buries the one sentence that is wrong.
            self.assertTrue(f"{named}, shipped — {counts[owner]} fields" in page,
                            f"show-file.md does not say {owner} has "
                            f"{counts[owner]} fields")


class TestWhatAnActivityCarriesIsDocumented(unittest.TestCase):
    """The table on the workflow page is the list of what an activity has.

    It is what a plugin author reads before writing a `Step`, and three fields
    -- `icon`, `title`, `hint` -- were added to the dataclass without reaching
    it. A field missing from the table is a feature nobody knows to use, which
    is the same failure as a documented field that does not exist.
    """

    def documented(self) -> set[str]:
        return names_in_table("architecture/workflow.md", "## Activities")

    def real(self) -> set[str]:
        return {f.name for f in dataclasses.fields(W.Activity)}

    def test_every_field_of_an_activity_is_in_the_table(self):
        missing = self.real() - self.documented()
        self.assertEqual(missing, set(),
                         f"the Activities table does not mention {sorted(missing)}")

    def test_nothing_is_in_the_table_that_an_activity_does_not_have(self):
        invented = self.documented() - self.real()
        self.assertEqual(invented, set(),
                         "the Activities table describes fields that are not "
                         f"there: {sorted(invented)}")


class TestThePluginPageNamesTheWholeEngine(unittest.TestCase):
    """`what-a-plugin-can-do.md` lists the engine's constants by name.

    It is the page a plugin author reads to find out what is importable, so a
    constant left out of it is a constant they will not use. `STATE_ACTIVE`
    was added to the engine and never reached the list.
    """

    def setUp(self):
        self.page = read("plugins/what-a-plugin-can-do.md")

    def test_every_state_constant_is_listed(self):
        for state in W.STATES:
            name = f"STATE_{state.upper()}"
            self.assertTrue(name in self.page,
                            f"{name} is a state and is not listed")

    def test_every_phase_is_listed(self):
        for phase in W.PHASES:
            self.assertTrue(f"`{phase}`" in self.page,
                            f"{phase} is a phase and is not listed")

    def test_every_hook_a_plugin_may_implement_raw_is_listed(self):
        for name in hook_names():
            self.assertTrue(name in self.page,
                            f"{name} is a hook and is not listed")


class TestTheReadmeCountsTheWorkflow(unittest.TestCase):
    """The README says how big the workflow is, in words.

    It said seventeen activities in seven phases when there were eighteen in
    eight. Nobody reading it could tell, and nobody writing an activity would
    think to look.
    """

    #: The README is prose, so its numbers are spelled.
    WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven",
             "eight", "nine", "ten", "eleven", "twelve", "thirteen",
             "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
             "nineteen", "twenty")

    def test_the_counts_are_the_real_ones(self):
        activities = W.builtin_registry()
        phases = {a.phase for a in activities.values()}
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        self.assertIn(f"{self.WORDS[len(activities)]} activities in "
                      f"{self.WORDS[len(phases)]} phases", readme)


if __name__ == "__main__":
    unittest.main()
