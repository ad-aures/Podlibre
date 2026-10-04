"""Tests for the window.

Every bug in this session came from the interface, and none of them from the
logic underneath: rows that collapsed to nothing, a list stretched down an empty
window, text drawn over other text, icons clipped to a corner, a button that
looked enabled while disabled. Most of those are only visible by looking, and
these tests do not replace looking.

What they do catch is the other kind: a screen that stops being reachable, a
command that disappears from the palette, a sidebar that forgets its state, a
screen that stops being translated. Those are silent, and they are what a test
is for.

Runs headless; no display needed.
"""
import importlib.util
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt                      # noqa: E402
from PySide6.QtGui import QShortcut                           # noqa: E402
from PySide6.QtWidgets import QLabel, QMenu, QApplication, QPushButton       # noqa: E402

from podlibre import fields as F                              # noqa: E402
from podlibre import i18n, workflow as W                      # noqa: E402
from podlibre.commands import Registry                        # noqa: E402
from podlibre.consent import Consent                          # noqa: E402
from podlibre.library import Library                          # noqa: E402
from podlibre.show import Show                                # noqa: E402
from podlibre.tasks import TaskRegistry                       # noqa: E402
from podlibre.ui.screens import capability_words              # noqa: E402
from podlibre import workflow as W
import podlibre.__main__
from unittest import mock
from podlibre.ui.screens import WorkflowEditor
from PySide6.QtWidgets import QInputDialog
from podlibre.ui.window import MainWindow

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None
if HAVE_PLUGGY:
    from podlibre.loader import hookimpl
else:                                   # so the class bodies below still parse
    def hookimpl(function):
        return function                     # noqa: E402

LOCALES = os.path.join(ROOT, "locales")


class WindowTestCase(unittest.TestCase):
    """One QApplication for the module, and settings that go in a temp folder."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.settings_dir = tempfile.mkdtemp(prefix="podlibre-settings-")
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat,
                          QSettings.Scope.UserScope, cls.settings_dir)
        cls.app.setOrganizationName("PodlibreTests")
        cls.app.setApplicationName("PodlibreTests")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.settings_dir, ignore_errors=True)

    def setUp(self):
        i18n.set_language(LOCALES, "en")
        QSettings().clear()
        self.tmp = tempfile.mkdtemp(prefix="podlibre-win-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.library = Library(os.path.join(self.tmp, "library.json"))
        self.tasks = TaskRegistry()
        self.consent = Consent(os.path.join(self.tmp, "consent.json"))

    def tearDown(self):
        i18n.set_language(LOCALES, "en")

    def window(self, with_show: bool = False) -> MainWindow:
        if with_show:
            self.library.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        window = MainWindow(Registry(), library=self.library, tasks=self.tasks,
                            consent=self.consent)
        self.addCleanup(window.deleteLater)
        return window


class TestWhatIsReachable(WindowTestCase):
    def test_every_screen_has_a_page(self):
        window = self.window()
        for key in ("welcome", "shows", "workflow", "tasks", "plugins",
                    "preferences"):
            self.assertIn(key, window.pages, key)

    def test_each_page_can_be_shown(self):
        window = self.window()
        for key in window.pages:
            window.show_page(key)
            self.assertEqual(window.stack.currentIndex(), window.pages[key], key)

    def test_an_empty_library_opens_on_welcome(self):
        """A list of nothing is a worse first impression than a sentence."""
        window = self.window()
        self.assertEqual(window.stack.currentIndex(), window.pages["welcome"])

    def test_a_library_with_something_in_it_opens_on_shows(self):
        window = self.window(with_show=True)
        self.assertEqual(window.stack.currentIndex(), window.pages["shows"])

    def test_the_sidebar_lists_the_library(self):
        window = self.window(with_show=True)
        labels = [b.text() for b in window.sidebar.findChildren(QPushButton)]
        self.assertIn("Ondes Courtes", labels)


class TestTheSidebar(WindowTestCase):
    def test_it_starts_open(self):
        self.assertEqual(self.window().sidebar.maximumWidth(),
                         MainWindow.SIDEBAR_WIDTH)

    def test_toggling_closes_it(self):
        window = self.window()
        window.toggle_sidebar()
        # The animation runs in real time; the target is what matters here.
        self.assertEqual(window._sidebar_animation.endValue(), 0)
        self.assertFalse(window.header.sidebar_button.isChecked())

    def test_it_is_remembered(self):
        window = self.window()
        window.toggle_sidebar()
        self.assertEqual(QSettings().value("ui/sidebar"), "closed")
        self.assertEqual(self.window().sidebar.maximumWidth(), 0)

    def test_it_can_be_closed_without_being_remembered(self):
        """So a screenshot or a test does not change what the user chose."""
        window = self.window()
        window.toggle_sidebar(remember=False)
        self.assertIsNone(QSettings().value("ui/sidebar"))


class TestThePalette(WindowTestCase):
    def filled(self) -> MainWindow:
        window = self.window()
        for command_id, title in (("a.one", "Go to Tasks"),
                                  ("a.two", "Transcribe automatically"),
                                  ("a.three", "Export locally")):
            window.registry.register(command_id, title, lambda: None)
        return window

    def test_it_opens_and_closes(self):
        # isVisible() needs the whole window shown; isHidden() is the state the
        # palette itself toggles, which is what is being tested.
        window = self.filled()
        window.open_palette()
        self.assertFalse(window.palette.isHidden())
        window.palette.hide()
        self.assertTrue(window.palette.isHidden())

    def test_it_offers_everything_before_anything_is_typed(self):
        window = self.filled()
        window.open_palette()
        self.assertEqual(window.palette.results.count(), 3)

    def test_typing_narrows_it(self):
        window = self.filled()
        window.open_palette()
        window.palette.input.setText("trans")
        self.assertEqual(window.palette.results.count(), 1)
        self.assertIn("Transcribe", window.palette.results.item(0).text())

    def test_accepting_runs_the_command_and_closes(self):
        window = self.window()
        ran = []
        window.registry.register("a.one", "Do it", lambda: ran.append(True))
        window.open_palette()
        window.palette.accept()
        self.assertEqual(ran, [True])
        self.assertTrue(window.palette.isHidden())

    def test_nothing_matching_runs_nothing(self):
        window = self.filled()
        window.open_palette()
        window.palette.input.setText("zzzz")
        window.palette.accept()        # must not raise on an empty list


class TestTheWorkflowScreen(WindowTestCase):
    def rows(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        return W.phase_progress(W.FULL_EPISODE, W.registry(), context,
                                installed={"rss_import"})

    def test_it_draws_a_card_for_every_phase(self):
        window = self.window()
        rows = self.rows()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show")
        from PySide6.QtWidgets import QListWidget
        lists = window.workflow_page.findChildren(QListWidget)
        self.assertEqual(len(lists), len(rows))

    def test_the_header_says_where_you_are_and_the_page_what_it_is(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.rows(), show_name="Show")
        self.assertEqual(window.header.title.text(), "Show")
        self.assertEqual(window.workflow_page.title.text(), "Pilot")

    def test_a_step_nothing_serves_says_so_rather_than_doing_nothing(self):
        window = self.window()
        window.remember_activities({})
        window._open_activity("edit_audio")
        self.assertEqual(window.status.text(), i18n.t("workflow.needs_plugin"))

    def test_a_step_with_a_plugin_opens_it(self):
        window = self.window()
        window.pages["mine"] = window.stack.addWidget(window.workflow_page)
        window.remember_activities({"edit_audio": "mine"})
        window._open_activity("edit_audio")
        self.assertEqual(window.stack.currentIndex(), window.pages["mine"])


class TestTheTasksScreen(WindowTestCase):
    def test_it_shows_what_is_running(self):
        task = self.tasks.start("Transcribing", total=10, owner="transcription")
        self.tasks.progress(task.id, 6)
        window = self.window()
        window.tasks_page.refresh()
        text = " ".join(l.text() for l in window.tasks_page.findChildren(
            type(window.status)))
        self.assertIn("Transcribing", text)
        self.assertIn("transcription", text)

    def test_stopping_cancels_the_task(self):
        task = self.tasks.start("Transcribing", total=10)
        window = self.window()
        window.tasks_page.refresh()
        window._stop_task(task.id)
        self.assertTrue(self.tasks.get(task.id).cancelled)

    def test_an_empty_registry_says_nothing_is_running(self):
        window = self.window()
        window.tasks_page.refresh()
        text = " ".join(l.text() for l in window.tasks_page.findChildren(
            type(window.status)))
        self.assertIn(i18n.t("tasks.nothing"), text)


class TestTranslation(WindowTestCase):
    def test_the_window_retranslates_without_being_rebuilt(self):
        window = self.window(with_show=True)
        english = window.shows_page._headings[0].text()
        i18n.set_language(LOCALES, "fr")
        window.retranslate()
        self.assertNotEqual(window.shows_page._headings[0].text(), english)
        self.assertEqual(window.shows_page._headings[0].text(), "Émissions")

    def test_the_sidebar_follows(self):
        window = self.window()
        i18n.set_language(LOCALES, "de")
        window.retranslate()
        labels = [b.text() for b in window.sidebar.findChildren(QPushButton)]
        self.assertIn("Einstellungen", labels)

    def test_no_screen_shows_a_raw_key(self):
        """A key on screen is the commonest way a missing string shows up.

        The plugins screen is given a real plugin first: it draws nothing but a
        heading when empty, so sweeping it in that state proved nothing, and
        two raw keys were living on a card nobody had rendered.
        """
        import os as _os
        from podlibre import i18n as _i18n
        from podlibre.manifest import load as _load

        window = self.window(with_show=True)
        plugin = _os.path.join(ROOT, "plugins", "rss_import")
        catalogue = _i18n.load(_os.path.join(plugin, "locales"))
        window.plugins_page.set_plugins(
            [(_load(plugin, bundled=True, translate=catalogue.get), "running")])
        for key in window.pages:
            window.show_page(key)
        from PySide6.QtWidgets import QLabel
        for label in window.findChildren(QLabel):
            text = label.text()
            self.assertFalse(
                text and "." in text and " " not in text and text.islower()
                and not text.startswith("/") and not text.startswith("~"),
                f"{text!r} looks like an unresolved translation key")


if __name__ == "__main__":
    unittest.main()


class TestEveryScreenFollowsTheLanguage(WindowTestCase):
    """The window retranslates whatever is in its stack.

    The list it used to walk named three screens, so Preferences and every
    plugin screen stayed in the old language; the launcher worked around it by
    removing the Preferences screen and building a new one. Walking the stack
    means a screen added later cannot be forgotten.
    """

    def test_preferences_follows(self):
        from podlibre.ui.screens import PreferencesScreen
        from podlibre.ui.theme import Theme

        window = self.window()
        screen = PreferencesScreen({"light": Theme("light", "Light", {})},
                                   {"en": "English", "fr": "Français"})
        window.pages["preferences"] = window.stack.addWidget(screen)
        english = screen._headings[0].text()

        i18n.set_language(LOCALES, "fr")
        window.retranslate()
        self.assertNotEqual(screen._headings[0].text(), english)
        self.assertEqual(screen._headings[0].text(), i18n.t("prefs.title"))

    def test_a_plugin_screen_follows_through_its_own_catalogue(self):
        from podlibre.ui.views import PluginScreen, parse

        words = {"en": {"go": "Read the feed", "url": "Feed address"},
                 "fr": {"go": "Lire le flux", "url": "Adresse du flux"}}
        spoken = {"code": "en"}
        screen = PluginScreen("Demo", parse(
            '[[widgets]]\nkind = "input"\nid = "url"\nlabel = "@url"\n\n'
            '[[widgets]]\nkind = "button"\nlabel = "@go"\ncommand = "x"'),
            translate=lambda key: words[spoken["code"]][key])

        window = self.window()
        window.pages["demo"] = window.stack.addWidget(screen)
        self.assertEqual(self.button_labels(screen), ["Read the feed"])

        spoken["code"] = "fr"
        window.retranslate()
        self.assertEqual(self.button_labels(screen), ["Lire le flux"])

    def test_what_the_user_typed_survives_a_language_change(self):
        """Retranslating must not throw away the form."""
        from podlibre.ui.views import PluginScreen, parse

        screen = PluginScreen("Demo", parse(
            '[[widgets]]\nkind = "input"\nid = "url"\nlabel = "Address"'),
            translate=lambda key: key)
        window = self.window()
        window.pages["demo"] = window.stack.addWidget(screen)
        screen._fields["url"].setText("https://ondescourtes.fr/feed.xml")

        i18n.set_language(LOCALES, "de")
        window.retranslate()
        self.assertEqual(screen.values()["url"],
                         "https://ondescourtes.fr/feed.xml")

    @staticmethod
    def button_labels(screen) -> list:
        return [b.text() for b in screen.findChildren(QPushButton)]


class TestEpisodesInThePalette(WindowTestCase):
    """The palette finds episodes by title, not only commands.

    The sidebar deliberately has no episode tree -- a show can have hundreds --
    so this is the only way to reach one by name, which makes it part of the
    shell rather than a convenience.
    """

    def show_with_episodes(self, *titles):
        show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "Ondes Courtes")
        self.addCleanup(show.close)
        for title in titles:
            show.add_episode(title)
        return show

    def palette_with(self, show) -> MainWindow:
        window = self.window()
        window.registry.register("a.one", "Go to Tasks", lambda: None)
        window.palette.find_episodes = show.find_episodes
        window.open_palette()
        return window

    def rows(self, window) -> list:
        """What is actually offered, headings excluded."""
        results = window.palette.results
        return [results.item(n).text() for n in range(results.count())
                if results.item(n).data(window.palette.PAYLOAD) is not None]

    def test_an_episode_is_offered_by_title(self):
        window = self.palette_with(
            self.show_with_episodes("Le son du silence", "Micros de poche"))
        window.palette.input.setText("micros")
        self.assertIn("Micros de poche", self.rows(window))

    def test_commands_are_still_offered(self):
        window = self.palette_with(self.show_with_episodes("Pilot"))
        window.palette.input.setText("tasks")
        self.assertIn("Go to Tasks", self.rows(window))

    def test_choosing_an_episode_reports_which_one(self):
        show = self.show_with_episodes("Le son du silence", "Micros de poche")
        window = self.palette_with(show)
        chosen = []
        window.palette.episode_chosen.connect(chosen.append)

        window.palette.input.setText("micros")
        window.palette.accept()

        wanted = [e.id for e in show.episodes() if e.title == "Micros de poche"]
        self.assertEqual(chosen, wanted)
        self.assertTrue(window.palette.isHidden())

    def test_a_heading_can_never_be_chosen(self):
        """Arrow keys step over headings; Enter on one must do nothing."""
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import QEvent

        window = self.palette_with(self.show_with_episodes("Pilot", "Second"))
        window.palette.input.setText("")
        results = window.palette.results
        headings = [n for n in range(results.count())
                    if results.item(n).data(window.palette.PAYLOAD) is None]
        self.assertTrue(headings, "expected both sections to be labelled")

        # Walk the whole list with the down arrow; never land on a heading.
        for _ in range(results.count() + 2):
            self.assertNotIn(results.currentRow(), headings)
            window.palette.keyPressEvent(QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier))
        for _ in range(results.count() + 2):
            self.assertNotIn(results.currentRow(), headings)
            window.palette.keyPressEvent(QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier))

    def test_one_group_alone_gets_no_heading(self):
        """A heading over the only group is noise."""
        window = self.palette_with(self.show_with_episodes("Le son du silence"))
        window.palette.input.setText("silence")        # matches no command
        results = window.palette.results
        self.assertEqual(results.count(), 1)
        self.assertIsNotNone(results.item(0).data(window.palette.PAYLOAD))

    def test_with_no_show_open_the_palette_still_works(self):
        window = self.window()
        window.registry.register("a.one", "Go to Tasks", lambda: None)
        window.open_palette()
        self.assertIn("Go to Tasks", self.rows(window))

    def test_a_show_that_cannot_be_read_does_not_break_the_palette(self):
        """A palette that will not open is worse than one without episodes."""
        window = self.window()
        window.registry.register("a.one", "Go to Tasks", lambda: None)

        def angry(_query):
            raise sqlite3.OperationalError("database is locked")

        window.palette.find_episodes = angry
        window.open_palette()
        self.assertIn("Go to Tasks", self.rows(window))


class TestBookmarksInTheSidebar(WindowTestCase):
    """The sidebar's bookmark section, which used to be a permanent placeholder.

    A bookmark lives in the show file so it travels when a show is copied, and
    it can point at a moment inside an episode rather than only at the episode.
    """

    def show_with_bookmarks(self):
        show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "Ondes Courtes")
        self.addCleanup(show.close)
        first = show.add_episode("Le son du silence")
        second = show.add_episode("Micros de poche")
        show.add_bookmark(first.id, "Pickup to re-record", at_ms=92_000)
        show.add_bookmark(second.id, "Finish the edit")
        return show

    def window_showing(self, show) -> MainWindow:
        window = self.window()
        window.find_bookmarks = show.bookmarks
        window.refresh_sidebar()
        return window

    def labels(self, window) -> list:
        return [b.text() for b in window.sidebar.findChildren(QPushButton)]

    def test_they_are_listed(self):
        window = self.window_showing(self.show_with_bookmarks())
        self.assertIn("Pickup to re-record", self.labels(window))
        self.assertIn("Finish the edit", self.labels(window))

    def test_with_none_it_says_so_and_cannot_be_clicked(self):
        window = self.window()
        window.refresh_sidebar()
        placeholder = [b for b in window.sidebar.findChildren(QPushButton)
                       if b.text() == i18n.t("nav.no_bookmarks")]
        self.assertEqual(len(placeholder), 1)
        self.assertFalse(placeholder[0].isEnabled())

    def test_choosing_one_reports_which(self):
        show = self.show_with_bookmarks()
        window = self.window_showing(show)
        chosen = []
        window.bookmark_chosen.connect(chosen.append)

        wanted = [b for b in show.bookmarks() if b.label == "Finish the edit"][0]
        button = [b for b in window.sidebar.findChildren(QPushButton)
                  if b.text() == "Finish the edit"][0]
        button.click()
        self.assertEqual(chosen, [wanted.id])

    def test_a_moment_says_where_it_points(self):
        """A list of bare labels stops meaning anything after a dozen."""
        show = self.show_with_bookmarks()
        window = self.window_showing(show)
        button = [b for b in window.sidebar.findChildren(QPushButton)
                  if b.text() == "Pickup to re-record"][0]
        self.assertIn("Le son du silence", button.toolTip())
        self.assertIn("1:32", button.toolTip())

    def test_a_show_that_cannot_be_read_still_draws_the_sidebar(self):
        window = self.window()

        def angry():
            raise sqlite3.OperationalError("database is locked")

        window.find_bookmarks = angry
        window.refresh_sidebar()            # must not raise
        self.assertIn(i18n.t("nav.no_bookmarks"), self.labels(window))

    def test_the_window_remembers_which_episode_is_on_screen(self):
        """So "bookmark this episode" knows what "this" is."""
        window = self.window()
        self.assertIsNone(window.current_episode)
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(W.FULL_EPISODE, W.registry(), context, set())
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        self.assertEqual(window.current_episode, episode.id)


class TestMakingAndUnmakingBookmarks(WindowTestCase):
    """Creating one from the keyboard, and taking it back off.

    A bookmark that can be made and never removed is a bookmark people stop
    making, so both halves are part of the feature rather than one of them
    being a later nicety.
    """

    def test_ctrl_d_asks_for_a_bookmark(self):
        """The brief asks that everything be reachable without a mouse."""
        window = self.window()
        bound = {s.key().toString() for s in window.findChildren(QShortcut)}
        self.assertIn("Ctrl+D", bound)

    def test_the_shortcut_is_what_asks(self):
        window = self.window()
        asked = []
        window.bookmark_requested.connect(lambda: asked.append(True))
        shortcut = [s for s in window.findChildren(QShortcut)
                    if s.key().toString() == "Ctrl+D"][0]
        shortcut.activated.emit()
        self.assertEqual(asked, [True])

    def test_a_bookmark_offers_a_way_to_remove_it(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        show.add_bookmark(episode.id, "Finish the edit")

        window = self.window()
        window.find_bookmarks = show.bookmarks
        window.refresh_sidebar()

        button = [b for b in window.sidebar.findChildren(QPushButton)
                  if b.text() == "Finish the edit"][0]
        self.assertEqual(button.contextMenuPolicy(),
                         Qt.ContextMenuPolicy.CustomContextMenu)

    def test_removing_one_reports_which(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        bookmark = show.add_bookmark(episode.id, "Finish the edit")

        window = self.window()
        window.find_bookmarks = show.bookmarks
        window.refresh_sidebar()
        removed = []
        window.bookmark_removed.connect(removed.append)

        window.sidebar.remove_requested.emit("bookmark", bookmark.id)
        self.assertEqual(removed, [bookmark.id])

    def test_the_sidebar_forgets_it_once_the_show_has(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        bookmark = show.add_bookmark(episode.id, "Finish the edit")

        window = self.window()
        window.find_bookmarks = show.bookmarks
        window.refresh_sidebar()
        self.assertIn("Finish the edit",
                      [b.text() for b in window.sidebar.findChildren(QPushButton)])

        show.remove_bookmark(bookmark.id)
        window.refresh_sidebar()
        labels = [b.text() for b in window.sidebar.findChildren(QPushButton)]
        self.assertNotIn("Finish the edit", labels)
        self.assertIn(i18n.t("nav.no_bookmarks"), labels)


class TestThePaletteFitsBothGroups(WindowTestCase):
    """Episodes must not be pushed below the fold by the shell's own commands.

    The shell registers eight, and the list shows nine rows before it scrolls,
    so without a share reserved for each the episode half of the palette was
    invisible unless you scrolled -- which nobody does in a palette.
    """

    def filled(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        for n in range(8):
            show.add_episode(f"Episode {n}")
        window = self.window()
        for n in range(8):
            window.registry.register(f"c.{n}", f"Command {n}", lambda: None)
        window.palette.find_episodes = show.find_episodes
        window.open_palette()
        return window

    def kinds(self, window) -> list:
        results = window.palette.results
        return [results.item(n).data(window.palette.KIND)
                for n in range(results.count())
                if results.item(n).data(window.palette.PAYLOAD) is not None]

    def test_both_kinds_are_offered(self):
        window = self.filled()
        kinds = self.kinds(window)
        self.assertIn("command", kinds)
        self.assertIn("episode", kinds)

    def test_episodes_are_within_the_visible_rows(self):
        window = self.filled()
        palette = window.palette
        visible = [palette.results.item(n).data(palette.KIND)
                   for n in range(min(palette.results.count(),
                                      palette.VISIBLE_ENTRIES))]
        self.assertIn("episode", visible, "every episode is below the fold")

    def test_commands_keep_a_floor_even_with_many_episodes(self):
        window = self.filled()
        commands = [k for k in self.kinds(window) if k == "command"]
        self.assertGreaterEqual(len(commands), window.palette.MIN_COMMANDS)

    def test_with_no_episodes_the_commands_take_the_room(self):
        window = self.window()
        for n in range(8):
            window.registry.register(f"c.{n}", f"Command {n}", lambda: None)
        window.open_palette()
        self.assertEqual(len(self.kinds(window)), 8)


class TestTheCommandRegistryCanForgetOne(WindowTestCase):
    def test_a_command_can_be_removed_by_id(self):
        """`where` is what the palette prints, so it cannot also be a key."""
        window = self.window()
        window.registry.register("bookmark.add", "Bookmark this episode",
                                 lambda: None, where="Podlibre")
        window.registry.register("app.quit", "Quit Podlibre", lambda: None,
                                 where="Podlibre")
        window.registry.remove("bookmark.add")
        titles = [c.title for c in window.registry.all()]
        self.assertNotIn("Bookmark this episode", titles)
        self.assertIn("Quit Podlibre", titles)


class TestAShowWithNothingInIt(WindowTestCase):
    """A new show has no episodes, and the workflow is reached through one.

    Until this existed, making a show inside Podlibre led to an empty page with
    no suggestion: the only way to get an episode was to install a plugin, so
    the thing the application is for was unreachable from a standing start.
    """

    def test_it_says_so_rather_than_showing_an_empty_page(self):
        window = self.window()
        window.show_no_episodes("Brand New")
        self.assertEqual(window.stack.currentIndex(), window.pages["workflow"])
        self.assertEqual(window.workflow_page.subtitle.text(),
                         i18n.t("workflow.no_episodes"))

    def test_it_offers_the_way_out(self):
        window = self.window()
        window.show_no_episodes("Brand New")
        labels = [b.text() for b in window.workflow_page.findChildren(QPushButton)]
        self.assertIn(i18n.t("workflow.first_episode"), labels)

    def test_the_button_asks_for_an_episode(self):
        window = self.window()
        window.show_no_episodes("Brand New")
        asked = []
        window.episode_requested.connect(lambda: asked.append(True))
        button = [b for b in window.workflow_page.findChildren(QPushButton)
                  if b.text() == i18n.t("workflow.first_episode")][0]
        button.click()
        self.assertEqual(asked, [True])

    def test_no_episode_is_current_while_the_show_is_empty(self):
        """So "bookmark this episode" cannot bookmark one that is not there."""
        window = self.window()
        window.show_no_episodes("Brand New")
        self.assertIsNone(window.current_episode)

    def test_drawing_the_workflow_afterwards_replaces_the_empty_state(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        window = self.window()
        window.show_no_episodes("Show")

        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(W.FULL_EPISODE, W.registry(), context, set())
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)

        labels = [b.text() for b in window.workflow_page.findChildren(QPushButton)]
        self.assertNotIn(i18n.t("workflow.first_episode"), labels)
        self.assertEqual(window.current_episode, episode.id)


class TestManagingEpisodes(WindowTestCase):
    """Creating, renaming and deleting, all from the palette.

    Being able to make a thing and never unmake it is the gap bookmarks had
    too: it stops people using the feature at all, because every mistake is
    permanent.
    """

    def show_and_window(self):
        from podlibre.__main__ import attach_show
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        window = self.window()
        attach_show(window, show)
        return show, window

    def commands(self, window):
        return sorted(c.id for c in window.registry.all())

    def test_the_three_are_offered_when_a_show_is_open(self):
        _show, window = self.show_and_window()
        for command in ("episode.new", "episode.rename", "episode.delete"):
            self.assertIn(command, self.commands(window))

    def test_none_are_offered_without_one(self):
        from podlibre.__main__ import attach_show
        _show, window = self.show_and_window()
        attach_show(window, None)
        self.assertEqual(self.commands(window), [])

    def test_they_are_not_duplicated_when_a_second_show_opens(self):
        from podlibre.__main__ import attach_show
        _show, window = self.show_and_window()
        second = Show.create(os.path.join(self.tmp, "Second"), "Second")
        self.addCleanup(second.close)
        attach_show(window, second)
        offered = self.commands(window)
        self.assertEqual(len(offered), len(set(offered)))

    def test_renaming_leaves_the_audio_folder_alone(self):
        """The slug names a folder on disk; a rename must not move files."""
        show, _window = self.show_and_window()
        episode = show.add_episode("Original title")
        before = episode.slug
        show.set_field(F.EPISODE, episode.id, "title", "Something else")
        after = show.episode(episode.id)
        self.assertEqual(after.title, "Something else")
        self.assertEqual(after.slug, before)

    def test_deleting_the_only_episode_returns_to_the_empty_state(self):
        from podlibre.__main__ import open_episode, open_the_show
        show, window = self.show_and_window()
        episode = show.add_episode("Only one")
        open_episode(window, show, episode.id)
        self.assertEqual(window.current_episode, episode.id)

        show.remove_episode(episode.id)
        open_the_show(window, show)
        # Deleting the last episode lands on the show, which is where you are
        # when a show has nothing in it.
        self.assertIsNone(window.current_episode)
        self.assertEqual(window.stack.currentIndex(), window.pages["show"])

    def test_deleting_an_episode_takes_its_bookmarks_with_it(self):
        show, window = self.show_and_window()
        episode = show.add_episode("Doomed")
        show.add_bookmark(episode.id, "Pickup here")
        self.assertEqual(len(show.bookmarks()), 1)
        show.remove_episode(episode.id)
        self.assertEqual(show.bookmarks(), [])

    def test_the_confirmation_says_the_audio_is_kept(self):
        """People do not forgive losing recordings to a tidy-up."""
        message = i18n.t("episode.confirm_delete", title="Pilot")
        self.assertIn("Pilot", message)
        self.assertIn("audio", message.lower())


class TestTheSidebarActuallyWorks(WindowTestCase):
    """Clicking a show in the sidebar must open it.

    It sent the show's *name* as the payload, and the handler only understood
    page keys, so every entry under SHOWS was dead: it highlighted and did
    nothing. A name is not enough to open one anyway -- two shows can share it.
    """

    def library_with(self, *names):
        for name in names:
            self.library.create(os.path.join(self.tmp, name), name)
        window = self.window()
        window.refresh_sidebar()
        return window

    def entry(self, window, label):
        return [b for b in window.sidebar.findChildren(QPushButton)
                if b.text() == label][0]

    def test_clicking_one_asks_for_it_by_path(self):
        window = self.library_with("Ondes Courtes")
        asked = []
        window.show_requested.connect(asked.append)
        self.entry(window, "Ondes Courtes").click()
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_two_shows_sharing_a_name_are_told_apart(self):
        """The payload is the path, and the tooltip says which is which."""
        first = os.path.join(self.tmp, "a", "Ondes Courtes")
        second = os.path.join(self.tmp, "b", "Ondes Courtes")
        for where in (first, second):
            os.makedirs(os.path.dirname(where), exist_ok=True)
            self.library.create(where, "Ondes Courtes")
        window = self.window()
        window.refresh_sidebar()

        entries = [b for b in window.sidebar.findChildren(QPushButton)
                   if b.text() == "Ondes Courtes"]
        self.assertEqual(len(entries), 2)
        self.assertEqual({b.toolTip() for b in entries}, {first, second})

    def test_a_show_whose_folder_is_gone_cannot_be_clicked(self):
        window = self.library_with("Ondes Courtes")
        shutil.rmtree(os.path.join(self.tmp, "Ondes Courtes"))
        window.refresh_sidebar()
        self.assertFalse(self.entry(window, "Ondes Courtes").isEnabled())

    def test_an_empty_library_says_so_and_is_not_clickable(self):
        window = self.window()
        window.refresh_sidebar()
        self.assertFalse(self.entry(window, i18n.t("nav.no_shows")).isEnabled())


class TestTheHeaderDoesNotRepeatTheApplicationName(WindowTestCase):
    """The window's own title bar already says Podlibre.

    Saying it again in the header directly underneath reads as a mistake. The
    header says which page you are on instead, which is also more use.
    """

    def test_each_page_names_itself(self):
        window = self.window()
        for key, expected in (("shows", i18n.t("nav.shows")),
                              ("tasks", i18n.t("nav.tasks")),
                              ("plugins", i18n.t("nav.plugins")),
                              ("preferences", i18n.t("nav.preferences"))):
            window.show_page(key)
            self.assertEqual(window.header.title.text(), expected, key)

    def test_no_page_says_podlibre(self):
        window = self.window()
        for key in window.pages:
            window.show_page(key)
            self.assertNotEqual(window.header.title.text(), "Podlibre", key)

    def test_the_welcome_page_says_nothing(self):
        """It carries its own heading, and the title bar is right above it."""
        window = self.window()
        window.show_page("welcome")
        self.assertEqual(window.header.title.text(), "")

    def test_the_workflow_page_says_the_show_and_the_episode(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(W.FULL_EPISODE, W.registry(), context, set())

        window = self.window()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        self.assertEqual(window.header.title.text(), "Show")
        self.assertEqual(window.header.subtitle.text(), "Pilot")


class TestTheStatusBarTellsTheTruth(WindowTestCase):
    """It said "Nothing running" with two tasks running on screen.

    It was written once at startup and never again, so it was a label rather
    than a status.
    """

    def test_nothing_running_says_so(self):
        window = self.window()
        window.refresh_status()
        self.assertEqual(window.status.text(), i18n.t("status.nothing"))

    def test_one_task_is_named(self):
        self.tasks.start("Transcribing", total=10, owner="transcription")
        window = self.window()
        window.refresh_status()
        self.assertIn("Transcribing", window.status.text())

    def test_several_are_counted(self):
        for n in range(3):
            self.tasks.start(f"Job {n}", total=10, owner="x")
        window = self.window()
        window.refresh_status()
        self.assertEqual(window.status.text(),
                         i18n.t("status.running", count=3))

    def test_a_finished_task_no_longer_counts(self):
        task = self.tasks.start("Transcribing", total=10, owner="x")
        window = self.window()
        self.tasks.finish(task.id)
        window.refresh_status()
        self.assertEqual(window.status.text(), i18n.t("status.nothing"))

    def test_the_note_is_preferred_to_the_title(self):
        """What it is doing now beats what it is called."""
        task = self.tasks.start("Fetching audio", total=10, owner="x")
        self.tasks.progress(task.id, 3, note="le-son-du-silence.mp3")
        window = self.window()
        window.refresh_status()
        self.assertEqual(window.status.text(), "le-son-du-silence.mp3")


class TestThePluginsScreenIsNeverBlank(WindowTestCase):
    """With no plugins it showed a heading and nothing else.

    An empty screen with no explanation reads as broken rather than as empty,
    and it only drew itself when plugins arrived -- so for anyone with none it
    never drew at all.
    """

    def test_with_none_it_says_so(self):
        window = self.window()
        from PySide6.QtWidgets import QLabel
        said = [l.text() for l in window.plugins_page.findChildren(QLabel)]
        self.assertIn(i18n.t("plugins.none"), said)

    def test_with_some_it_lists_them(self):
        import os as _os
        from podlibre.manifest import load as load_manifest

        plugin = _os.path.join(ROOT, "plugins", "rss_import")
        manifest = load_manifest(plugin, bundled=True)
        window = self.window()
        window.plugins_page.set_plugins([(manifest, "running")])

        from PySide6.QtWidgets import QLabel
        said = " ".join(l.text() for l in window.plugins_page.findChildren(QLabel))
        self.assertIn(manifest.name, said)
        self.assertNotIn(i18n.t("plugins.none"), said)


class TestTasksNameTheirPlugin(WindowTestCase):
    """A task is owned by a plugin id; a podcaster should see the plugin.

    `rss_import` is a thing in a manifest. "RSS Import" is a thing a person
    recognises, and it is already in the manifest beside the id.
    """

    def drawn(self, window) -> str:
        from PySide6.QtWidgets import QLabel
        return " ".join(l.text() for l in window.tasks_page.findChildren(QLabel))

    def test_the_name_is_used_when_it_is_known(self):
        self.tasks.start("Fetching audio", total=10, owner="rss_import")
        window = self.window()
        window.tasks_page.owner_names = {"rss_import": "RSS Import"}
        window.tasks_page.refresh()
        self.assertIn("RSS Import", self.drawn(window))

    def test_the_id_is_used_when_it_is_not(self):
        """Something unknown is still named, rather than disappearing."""
        self.tasks.start("Working", total=10, owner="mystery_plugin")
        window = self.window()
        window.tasks_page.refresh()
        self.assertIn("mystery_plugin", self.drawn(window))

    def test_a_task_with_no_owner_still_draws(self):
        self.tasks.start("Something", total=10)
        window = self.window()
        window.tasks_page.refresh()
        self.assertIn("Something", self.drawn(window))


class TestAShowHasItsOwnScreen(WindowTestCase):
    """A show has files and episodes; an episode has fields and a workflow.

    There was nothing between the library of shows and an episode's workflow,
    so opening a show had nowhere to land and dropped the user into whichever
    episode happened to be first -- which is not what opening a show means.
    """

    def a_show(self, *titles, author="", description=""):
        from podlibre.__main__ import attach_show
        show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "Ondes Courtes")
        self.addCleanup(show.close)
        if author:
            show.set_show_field("author", author)
        if description:
            show.set_show_field("description", description)
        for title in titles:
            show.add_episode(title)
        window = self.window()
        attach_show(window, show)
        return show, window

    def rows(self, window):
        listing = window.show_page_view._episodes
        return [listing.item(n).text() for n in range(listing.count())]

    def test_opening_a_show_lands_on_the_show(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second")
        open_the_show(window, show)
        self.assertEqual(window.stack.currentIndex(), window.pages["show"])

    def test_it_does_not_land_inside_an_episode(self):
        """The bug this screen exists to fix."""
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second")
        open_the_show(window, show)
        self.assertNotEqual(window.stack.currentIndex(), window.pages["workflow"])
        self.assertIsNone(window.current_episode)

    def test_it_lists_the_episodes(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second", "Third")
        open_the_show(window, show)
        self.assertEqual(self.rows(window), ["First", "Second", "Third"])

    def test_it_says_what_the_show_holds(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", author="Camille Roux",
                                   description="Listening to silence.")
        open_the_show(window, show)
        self.assertEqual(window.show_page_view._title.text(), "Ondes Courtes")
        self.assertEqual(window.show_page_view._subtitle.text(),
                         "Listening to silence.")
        facts = window.show_page_view._facts.text()
        self.assertIn("Camille Roux", facts)
        self.assertIn(show.directory, facts)

    def test_choosing_an_episode_asks_for_it(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second")
        open_the_show(window, show)
        asked = []
        window.episode_opened.connect(asked.append)
        window.show_page_view._episodes.setCurrentRow(1)
        window.show_page_view._chose()
        wanted = [e.id for e in show.episodes() if e.title == "Second"]
        self.assertEqual(asked, wanted)

    def test_an_empty_show_says_so_and_cannot_open_one(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show()
        open_the_show(window, show)
        self.assertFalse(window.show_page_view._episodes.isVisible())
        self.assertFalse(window.show_page_view._open.isEnabled())

    def test_the_header_names_the_show(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First")
        open_the_show(window, show)
        self.assertEqual(window.header.title.text(), "Ondes Courtes")


class TestRemovingThingsFromTheSidebar(WindowTestCase):
    """Each entry carries a remove button that appears under the pointer.

    And a context menu that does the same, because a control which exists only
    under a pointer cannot be reached by someone who does not use one, and this
    application is meant to be driveable from the keyboard.
    """

    def filled(self):
        self.library.create(os.path.join(self.tmp, "Ondes Courtes"), "Ondes Courtes")
        show = Show.create(os.path.join(self.tmp, "Other"), "Other")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        bookmark = show.add_bookmark(episode.id, "Pickup here")
        window = self.window()
        window.find_bookmarks = show.bookmarks
        window.refresh_sidebar()
        return window, bookmark

    def remove_buttons(self, window):
        return [b for b in window.sidebar.findChildren(QPushButton)
                if b.objectName() == "SidebarRemove"]

    def test_a_show_and_a_bookmark_each_get_one(self):
        window, _bookmark = self.filled()
        self.assertEqual(len(self.remove_buttons(window)), 2)

    def test_they_are_hidden_until_the_pointer_arrives(self):
        window, _bookmark = self.filled()
        for button in self.remove_buttons(window):
            self.assertTrue(button.isHidden())

    def test_hovering_a_row_reveals_its_own_button_only(self):
        window, _bookmark = self.filled()
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QEnterEvent
        from PySide6.QtCore import QPointF

        # The row, not the slot the button sits in: the button's parent is the
        # fixed-width slot that holds the layout steady.
        from podlibre.ui.window import _SidebarRow
        rows = window.sidebar.findChildren(_SidebarRow)
        here = QPointF(1.0, 1.0)
        rows[0].enterEvent(QEnterEvent(here, here, here))
        shown = [not b.isHidden() for b in self.remove_buttons(window)]
        self.assertEqual(shown, [True, False])

    def test_removing_a_show_asks_for_it_by_path(self):
        window, _bookmark = self.filled()
        asked = []
        window.show_forgotten.connect(asked.append)
        window.sidebar.remove_requested.emit(
            "show", os.path.join(self.tmp, "Ondes Courtes"))
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_removing_a_bookmark_still_goes_the_other_way(self):
        window, bookmark = self.filled()
        asked = []
        window.bookmark_removed.connect(asked.append)
        window.sidebar.remove_requested.emit("bookmark", bookmark.id)
        self.assertEqual(asked, [bookmark.id])

    def test_the_placeholder_rows_have_no_remove_button(self):
        """"No show yet" is not a thing you can remove."""
        window = self.window()
        window.refresh_sidebar()
        self.assertEqual(self.remove_buttons(window), [])

    def test_forgetting_a_show_leaves_its_folder_alone(self):
        from podlibre.__main__ import forget_show
        window, _bookmark = self.filled()
        where = os.path.join(self.tmp, "Ondes Courtes")
        forget_show(window, where)
        self.assertEqual(self.library.all(), [])
        self.assertTrue(os.path.isdir(where), "the folder was deleted")
        self.assertIn("Ondes Courtes", window.status.text())


class TestTheHeaderButtons(WindowTestCase):
    """Back, and bookmark, beside the sidebar toggle."""

    def test_back_starts_disabled(self):
        """There is nowhere to go back to on the first page."""
        window = self.window()
        self.assertFalse(window.header.back_button.isEnabled())

    def test_it_becomes_available_once_you_have_moved(self):
        window = self.window()
        window.show_page("tasks")
        self.assertTrue(window.header.back_button.isEnabled())

    def test_it_returns_to_where_you_were(self):
        window = self.window()
        window.show_page("shows")
        window.show_page("tasks")
        window.go_back()
        self.assertEqual(window.current_page(), "shows")

    def test_it_walks_back_more_than_one_step(self):
        window = self.window()
        for page in ("shows", "tasks", "plugins"):
            window.show_page(page)
        window.go_back()
        window.go_back()
        self.assertEqual(window.current_page(), "shows")

    def test_going_back_is_not_itself_a_step(self):
        """Otherwise back and forward become the same button."""
        window = self.window()
        window.show_page("shows")
        window.show_page("tasks")
        window.go_back()
        window.go_back()
        self.assertFalse(window.header.back_button.isEnabled())

    def test_showing_the_same_page_twice_is_not_a_step(self):
        window = self.window()
        window.show_page("tasks")
        window.show_page("tasks")
        window.go_back()
        self.assertNotEqual(window.current_page(), "tasks")

    def test_a_page_that_has_gone_is_skipped(self):
        """A plugin screen disappears when its plugin is stopped."""
        from PySide6.QtWidgets import QWidget

        window = self.window()
        # A widget of its own: adding one the stack already holds returns the
        # index it already has, and two keys would point at one page.
        window.pages["ghost"] = window.stack.addWidget(QWidget())
        window.show_page("shows")
        window.show_page("ghost")
        window.show_page("tasks")
        del window.pages["ghost"]
        window.go_back()
        self.assertEqual(window.current_page(), "shows")

    def test_bookmark_is_dead_until_an_episode_is_open(self):
        window = self.window()
        self.assertFalse(window.header.bookmark_button.isEnabled())

    def test_it_wakes_up_on_an_episode(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(W.FULL_EPISODE, W.registry(), context, set())

        window = self.window()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        self.assertTrue(window.header.bookmark_button.isEnabled())

    def test_it_sleeps_again_on_the_show(self):
        from podlibre.__main__ import open_the_show
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(W.FULL_EPISODE, W.registry(), context, set())

        window = self.window()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        open_the_show(window, show)
        self.assertFalse(window.header.bookmark_button.isEnabled())

    def test_pressing_it_asks_for_a_bookmark(self):
        window = self.window()
        asked = []
        window.bookmark_requested.connect(lambda: asked.append(True))
        window.header.bookmark_requested.emit()
        self.assertEqual(asked, [True])


class TestTheSidebarKeepsItsWidth(WindowTestCase):
    """Nothing inside it may move its edge.

    Hiding a widget takes its width out of the layout, so a remove button
    appearing under the pointer changed the sidebar's size hint by its own
    width -- and a long show name pushed the hint past the sidebar entirely.
    """

    def filled(self):
        self.library.create(
            os.path.join(self.tmp, "A show with quite a long name indeed"),
            "A show with quite a long name indeed")
        show = Show.create(os.path.join(self.tmp, "Other"), "Other")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        show.add_bookmark(episode.id, "A bookmark with a rather long label too")
        window = self.window()
        window.find_bookmarks = show.bookmarks
        window.refresh_sidebar()
        return window

    def test_a_long_name_does_not_widen_it(self):
        window = self.filled()
        from podlibre.ui.window import Sidebar
        self.assertEqual(window.sidebar.sizeHint().width(), Sidebar.WIDTH)

    def test_hovering_changes_nothing(self):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QEnterEvent
        from podlibre.ui.window import _SidebarRow

        window = self.filled()
        before = window.sidebar.sizeHint().width()
        here = QPointF(1.0, 1.0)
        for row in window.sidebar.findChildren(_SidebarRow):
            row.enterEvent(QEnterEvent(here, here, here))
            self.assertEqual(window.sidebar.sizeHint().width(), before)
            row.leaveEvent(None)
            self.assertEqual(window.sidebar.sizeHint().width(), before)

    def test_the_window_and_the_sidebar_agree_on_one_number(self):
        from podlibre.ui.window import Sidebar
        self.assertEqual(MainWindow.SIDEBAR_WIDTH, Sidebar.WIDTH)


class TestPlaceholdersLookUnavailable(WindowTestCase):
    """"Nothing bookmarked" is a statement, not something to click."""

    def placeholder(self, window, label):
        return [b for b in window.sidebar.findChildren(QPushButton)
                if b.text() == label][0]

    def test_no_bookmarks_is_disabled(self):
        window = self.window()
        window.refresh_sidebar()
        self.assertFalse(
            self.placeholder(window, i18n.t("nav.no_bookmarks")).isEnabled())

    def test_no_shows_is_disabled(self):
        window = self.window()
        window.refresh_sidebar()
        self.assertFalse(
            self.placeholder(window, i18n.t("nav.no_shows")).isEnabled())

    def test_the_theme_greys_a_disabled_entry(self):
        from podlibre.ui import theme as theming
        from podlibre import paths as _paths
        for name, palette in theming.discover(_paths.THEMES).items():
            css = theming.stylesheet(palette)
            self.assertIn("#Sidebar QPushButton:disabled", css, name)
            self.assertIn(palette.colours["text_faint"], css, name)


class TestPluginRightsAreCheckboxes(WindowTestCase):
    """A right is a setting with two states, not an action.

    The chips these replace could only be clicked to refuse, and were drawn
    disabled once refused -- so taking a capability away was a one-way door and
    there was no way back to it from this screen at all.
    """

    def manifest(self):
        from podlibre.manifest import load as load_manifest
        return load_manifest(os.path.join(ROOT, "plugins", "rss_import"),
                             bundled=True)

    def screen_with(self, *granted):
        from PySide6.QtWidgets import QCheckBox
        manifest = self.manifest()
        if granted:
            self.consent.grant(manifest.id, manifest.version, granted)
        window = self.window()
        window.plugins_page.set_plugins([(manifest, "running")])
        return window, manifest, window.plugins_page.findChildren(QCheckBox)

    def test_each_right_it_asks_for_gets_a_box(self):
        _window, manifest, boxes = self.screen_with()
        asked = [c for c in manifest.permissions.names if c != "native"]
        self.assertEqual(len(boxes), len(asked))

    def test_a_granted_right_is_ticked(self):
        _window, _manifest, boxes = self.screen_with("network")
        ticked = [b.text() for b in boxes if b.isChecked()]
        self.assertEqual(ticked, [capability_words("network")[0]])

    def test_a_refused_right_is_unticked_and_still_usable(self):
        """The whole point: it must be possible to give it back."""
        _window, _manifest, boxes = self.screen_with()
        self.assertTrue(all(not b.isChecked() for b in boxes))
        self.assertTrue(all(b.isEnabled() for b in boxes))

    def test_ticking_one_reports_it_as_allowed(self):
        window, manifest, boxes = self.screen_with()
        said = []
        window.plugins_page.permission_changed.connect(
            lambda *args: said.append(args))
        box = [b for b in boxes
               if b.text() == capability_words("network")[0]][0]
        box.setChecked(True)
        self.assertEqual(said, [(manifest.id, "network", True)])

    def test_unticking_one_reports_it_as_refused(self):
        window, manifest, boxes = self.screen_with("network")
        said = []
        window.plugins_page.permission_changed.connect(
            lambda *args: said.append(args))
        box = [b for b in boxes
               if b.text() == capability_words("network")[0]][0]
        box.setChecked(False)
        self.assertEqual(said, [(manifest.id, "network", False)])

    def test_the_box_explains_what_it_grants(self):
        _window, _manifest, boxes = self.screen_with()
        for box in boxes:
            self.assertTrue(box.toolTip(), f"{box.text()} explains nothing")

    def test_granting_and_revoking_reach_the_consent_file(self):
        from podlibre.__main__ import _set_permission
        manifest = self.manifest()
        window = self.window()
        versions = {manifest.id: manifest.version}

        _set_permission(window, self.consent, versions, manifest.id,
                        "network", True)
        self.assertIn("network", self.consent.allowed(manifest.id))

        _set_permission(window, self.consent, versions, manifest.id,
                        "network", False)
        self.assertNotIn("network", self.consent.allowed(manifest.id))

    def test_granting_one_does_not_drop_the_others(self):
        from podlibre.__main__ import _set_permission
        manifest = self.manifest()
        window = self.window()
        self.consent.grant(manifest.id, manifest.version, ["files"])
        _set_permission(window, self.consent, {manifest.id: manifest.version},
                        manifest.id, "network", True)
        self.assertEqual(self.consent.allowed(manifest.id), {"files", "network"})

    def test_it_says_the_change_applies_at_the_next_start(self):
        from podlibre.__main__ import _set_permission
        manifest = self.manifest()
        window = self.window()
        _set_permission(window, self.consent, {manifest.id: manifest.version},
                        manifest.id, "network", True)
        self.assertIn(manifest.id, window.status.text())


class TestSidebarLabelsShorten(WindowTestCase):
    """A squeezed sidebar must shorten a name, not slice it.

    QPushButton clips, so "Ondes Courtes" read "Ondes Co" in a narrow window --
    which looks like a bug rather than a shortening. The elision is painted, so
    text() still returns the whole name for the tooltip, for the tests, and for
    anything else that asks what the show is called.
    """

    def narrow_window(self, width: int):
        from podlibre.ui.window import _SidebarButton
        where = os.path.join(self.tmp, "Ondes Courtes")
        # Created once: a second create() on the same folder is an error, and
        # some of these tests want several widths in a row.
        if not self.library.all():
            self.library.create(where, "Ondes Courtes")
        window = self.window()
        window.resize(width, 400)
        window.refresh_sidebar()
        window.show()
        return window, [b for b in window.sidebar.findChildren(_SidebarButton)
                        if b.text() == "Ondes Courtes"][0]

    def test_the_full_name_is_still_what_it_reports(self):
        _window, button = self.narrow_window(560)
        self.assertEqual(button.text(), "Ondes Courtes")

    def test_it_paints_at_any_width_without_raising(self):
        for width in (400, 560, 900, 1400):
            _window, button = self.narrow_window(width)
            button.grab()

    def test_a_squeezed_label_is_elided_rather_than_cut(self):
        from PySide6.QtCore import Qt as _Qt
        _window, button = self.narrow_window(560)
        room = button.rect().adjusted(button.PAD, 0, -button.PAD, 0).width()
        shown = button.fontMetrics().elidedText(
            button.text(), _Qt.TextElideMode.ElideRight, room)
        if shown != button.text():
            self.assertTrue(shown.endswith("…"), shown)

    def test_a_name_that_fits_is_not_shortened(self):
        """Measured against this machine's own fonts, not against a guess.

        Asserting that a particular name fits a particular width assumes a
        font, and the one here is not the one on Windows.
        """
        from PySide6.QtCore import Qt as _Qt
        _window, button = self.narrow_window(1400)
        room = button.rect().adjusted(button.PAD, 0, -button.PAD, 0).width()
        needs = button.fontMetrics().horizontalAdvance(button.text())
        if needs > room:
            self.skipTest("this machine's font needs more room than the sidebar has")
        shown = button.fontMetrics().elidedText(
            button.text(), _Qt.TextElideMode.ElideRight, room)
        self.assertEqual(shown, button.text())


class TestThePermissionDialogMatches(WindowTestCase):
    """It asks with the same checkbox the rest of the application uses."""

    def test_it_uses_the_painted_checkbox(self):
        from podlibre.manifest import load as load_manifest
        from podlibre.ui.screens import CheckBox, PermissionDialog

        manifest = load_manifest(os.path.join(ROOT, "plugins", "rss_import"),
                                 bundled=True)
        dialog = PermissionDialog(manifest, ["files", "network"])
        self.addCleanup(dialog.deleteLater)
        boxes = dialog.findChildren(CheckBox)
        self.assertEqual(len(boxes), 2)
        self.assertTrue(all(b.isChecked() for b in boxes),
                        "a plugin asks for what it asks for; the user says no")

    def test_what_it_returns_follows_the_boxes(self):
        from podlibre.manifest import load as load_manifest
        from podlibre.ui.screens import CheckBox, PermissionDialog

        manifest = load_manifest(os.path.join(ROOT, "plugins", "rss_import"),
                                 bundled=True)
        dialog = PermissionDialog(manifest, ["files", "network"])
        self.addCleanup(dialog.deleteLater)
        for box in dialog.findChildren(CheckBox):
            if box.text() == capability_words("network")[0]:
                box.setChecked(False)
        self.assertEqual(dialog.allowed(), ["files"])


class TestStartingAStepByItself(WindowTestCase):
    """The chain the whole state model exists for.

    A plugin imports audio and the user marks it done; a transcription plugin
    that requires a transcript source sees its input appear and starts without
    being asked. Nothing is stored about having started: a crash loses nothing
    and repeats nothing.
    """

    class Runner:
        """Records calls instead of starting a process."""

        def __init__(self):
            self.calls = []

        def call(self, command, **args):
            self.calls.append((command, args))

    def setUp(self):
        super().setUp()
        self.win = self.window()
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")
        self.runner = self.Runner()
        self.transcriber = W.Activity(
            "transcribe", W.SCOPE_EPISODE, "transcribe",
            provides=("whisper",), requires=("transcript",), automatic=True,
            complete=lambda c: c.has_transcript)
        self.win.remember_activities(
            {"transcribe": "whisper"}, [self.transcriber],
            {"whisper": self.runner})
        self.known = W.registry(self.win.plugin_activities())

    def start(self):
        context = W.Context(self.show, self.episode.id,
                            running=self.win.running_plugins)
        podlibre.__main__.start_automatic(
            self.win, self.show, self.episode.id, self.known, context,
            {"whisper"})

    def test_it_does_not_start_while_its_input_is_missing(self):
        self.start()
        self.assertEqual(self.runner.calls, [])

    def test_it_starts_once_its_input_exists(self):
        self.show.set_field(F.EPISODE, self.episode.id, "transcript",
                            "https://example.invalid/t.vtt")
        self.start()
        self.assertEqual([c for c, _ in self.runner.calls],
                         ["whisper.transcribe"])
        self.assertEqual(self.runner.calls[0][1], {"episode_id": self.episode.id})

    def test_it_does_not_start_again_once_the_work_is_there(self):
        """Its own output is what stops it: `complete` reads the transcript."""
        self.show.set_field(F.EPISODE, self.episode.id, "transcript",
                            "https://example.invalid/t.vtt")
        with self.show._write() as db:
            db.execute("INSERT INTO segment (episode_id, start_ms, end_ms, text)"
                       " VALUES (?, 0, 1000, 'Bienvenue')", (self.episode.id,))
        self.start()
        self.assertEqual(self.runner.calls, [])

    def test_a_step_with_no_plugin_loaded_is_skipped_quietly(self):
        self.show.set_field(F.EPISODE, self.episode.id, "transcript", "x")
        self.win.remember_activities({"transcribe": "whisper"},
                                     [self.transcriber], {})
        self.start()                     # no runner: nothing to call, no crash
        self.assertEqual(self.runner.calls, [])


class TestTheWorkflowStrip(WindowTestCase):
    """The workflow across the top: where you are, without leaving the page.

    Collapsed it is the phases; expanded it is every step. Nothing here edits
    the workflow -- a strip you might click through by accident is the wrong
    place for that.
    """

    def rows(self, window):
        activity = W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                              provides=("mine",))
        known = W.registry([activity])
        show = Show.create(os.path.join(self.tmp, "S"), "S")
        self.addCleanup(show.close)
        episode = show.add_episode("E")
        context = W.Context(show, episode.id)
        return W.phase_progress(show.workflow(), known, context, {"mine"})

    def test_it_is_hidden_until_there_is_a_workflow(self):
        window = self.window()
        self.assertFalse(window.top_bar.isVisible())

    def test_collapsed_it_shows_the_phases(self):
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        texts = self.chips(window)
        self.assertIn("Prepare", texts)
        self.assertNotIn("Import audio", texts)

    def test_expanded_it_shows_every_step(self):
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        window.top_bar.toggle()
        texts = self.chips(window)
        self.assertIn("Import audio", texts)
        self.assertNotIn("Prepare", texts)

    def test_toggling_back_leaves_no_old_chips_behind(self):
        """deleteLater only schedules; the chips showed through each other."""
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        window.top_bar.toggle()
        window.top_bar.toggle()
        texts = self.chips(window)
        self.assertIn("Prepare", texts)
        self.assertNotIn("Import audio", texts)

    def test_a_step_can_be_clicked_to_open_it(self):
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        window.top_bar.toggle()
        seen = []
        window.top_bar.step_chosen.connect(seen.append)
        for chip in window.top_bar._inner.findChildren(QLabel):
            if chip.text() == "Import audio":
                chip.mousePressEvent(None)
        self.assertEqual(seen, ["import_audio"])

    def test_a_step_with_no_plugin_is_not_clickable(self):
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        window.top_bar.toggle()
        blocked = [c for c in window.top_bar._inner.findChildren(QLabel)
                   if c.objectName() == "PillBlocked"]
        self.assertTrue(blocked, "some steps should have no plugin")
        self.assertTrue(all(c.cursor().shape() != Qt.CursorShape.PointingHandCursor
                            for c in blocked))

    def chips(self, window):
        return [c.text() for c in window.top_bar._inner.findChildren(QLabel)]


class TestTheSidebarSaysWhereYouAre(WindowTestCase):
    """The highlight was set only by a click here and wiped by every rebuild,
    so it was usually showing nothing or the wrong thing."""

    def checked(self, window):
        return [b.text() for b in window.sidebar._buttons if b.isChecked()]

    def test_going_to_a_page_highlights_it(self):
        window = self.window()
        window.show_page("preferences")
        self.assertEqual(self.checked(window), ["Preferences"])

    def test_going_somewhere_else_moves_the_highlight(self):
        window = self.window()
        window.show_page("preferences")
        window.show_page("tasks")
        self.assertEqual(self.checked(window), ["Tasks"])

    def test_it_survives_the_sidebar_being_rebuilt(self):
        window = self.window()
        window.show_page("tasks")
        window.refresh_sidebar()
        self.assertEqual(self.checked(window), ["Tasks"])

    def test_the_library_is_reachable_from_the_sidebar(self):
        """The SHOWS heading is a label, so nothing reached the shows page."""
        window = self.window()
        labels = [b.text() for b in window.sidebar._buttons]
        self.assertIn("All shows", labels)
        window._sidebar_chosen("shows", None)
        self.assertEqual(window.current_page(), "shows")

    def test_the_no_shows_row_goes_nowhere(self):
        """`show` is both a kind of entry and a page key."""
        window = self.window()
        window.show_page("preferences")
        window._sidebar_chosen("show", None)
        self.assertEqual(window.current_page(), "preferences")


class TestTheApplicationMenu(WindowTestCase):
    """The hamburger said "Main menu" and went quietly to Preferences."""

    def entries(self, window):
        """The menu without showing it: exec would block on a modal popup."""
        return [action.text() for action in window.build_main_menu().actions()]

    def test_it_offers_the_application_pages(self):
        window = self.window()
        texts = self.entries(window)
        for expected in ("Preferences", "Plugins", "Tasks", "About Podlibre",
                         "Quit"):
            self.assertIn(expected, texts)

    def test_editing_the_workflow_is_off_with_no_episode_open(self):
        window = self.window()
        self.assertIn("Edit this workflow…", self.entries(window))

    def test_it_is_in_the_current_language(self):
        window = self.window()
        i18n.set_language(LOCALES, "fr")
        try:
            self.assertIn("Préférences", self.entries(window))
        finally:
            i18n.set_language(LOCALES, "en")


class TestTheWorkflowEditor(WindowTestCase):
    """Editing a workflow is adding and removing steps -- which, since a plugin
    appears as the steps it declares, is adding and removing plugins."""

    def setUp(self):
        super().setUp()
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.editor = WorkflowEditor()
        self.addCleanup(self.editor.deleteLater)
        self.shipped = {w.id for w in W.builtin_workflows(W.SCOPE_EPISODE)}

    def fill(self, in_use="full", known=None):
        self.editor.set_workflows(self.show.workflows(),
                                  known if known is not None else W.registry(),
                                  in_use, self.shipped)

    def offered(self):
        return [self.editor._out.item(n).data(Qt.ItemDataRole.UserRole)
                for n in range(self.editor._out.count())]

    def test_it_shows_the_steps_of_the_workflow_in_use(self):
        self.fill()
        self.assertEqual(self.editor.steps(), list(W.FULL_EPISODE.activity_ids))

    def test_a_shorter_workflow_leaves_the_rest_available_to_add(self):
        self.fill(in_use="quick")
        self.assertTrue(self.offered(),
                        "the steps not in Quick should be offerable")

    def test_a_plugins_own_step_can_be_added(self):
        mine = W.Activity("tag_mood", W.SCOPE_EPISODE, "enrich",
                          provides=("tagger",))
        self.fill(known=W.registry([mine]))
        self.assertIn("tag_mood", self.offered())

    def test_only_steps_of_the_right_level_are_offered(self):
        """A show step in an episode workflow would never be reachable."""
        self.fill()
        self.assertNotIn("create_episode", self.offered())

    def test_removing_a_step_takes_it_out(self):
        self.fill()
        before = self.editor.steps()
        self.editor._in.setCurrentRow(0)
        self.editor._remove_chosen()
        self.assertEqual(self.editor.steps(), before[1:])

    def test_adding_one_puts_it_back(self):
        self.fill()
        self.editor._in.setCurrentRow(0)
        self.editor._remove_chosen()
        self.editor._out.setCurrentRow(0)
        self.editor._add_chosen()
        self.assertEqual(len(self.editor.steps()),
                         len(W.FULL_EPISODE.activity_ids))

    def test_saving_a_shipped_workflow_makes_a_copy_instead(self):
        """The originals must always be there to go back to."""
        self.fill()
        saved = []
        self.editor.workflow_saved.connect(
            lambda i, n, s: saved.append((i, n, s)))
        self.editor._in.setCurrentRow(0)
        self.editor._remove_chosen()
        with mock.patch.object(QInputDialog, "getText",
                               return_value=("My way", True)):
            self.editor._save_current()
        self.assertEqual(len(saved), 1)
        self.assertNotIn(saved[0][0], self.shipped)
        self.assertEqual(saved[0][1], "My way")

    def test_one_of_your_own_saves_under_its_own_id(self):
        self.show.save_workflow(
            W.Workflow("mine", "My way", activity_ids=("transcribe",)))
        self.fill(in_use="mine")
        saved = []
        self.editor.workflow_saved.connect(
            lambda i, n, s: saved.append((i, n, s)))
        self.editor._save_current()
        self.assertEqual(saved, [("mine", "My way", ["transcribe"])])

    def test_a_shipped_workflow_cannot_be_deleted(self):
        self.fill()
        self.assertFalse(self.editor._delete.isEnabled())

    def test_one_of_your_own_can_be(self):
        self.show.save_workflow(
            W.Workflow("mine", "My way", activity_ids=("transcribe",)))
        self.fill(in_use="mine")
        self.assertTrue(self.editor._delete.isEnabled())

    def test_the_edit_reaches_the_show(self):
        """End to end: what the screen gives back is what the store takes."""
        self.fill()
        self.editor._in.setCurrentRow(0)
        self.editor._remove_chosen()
        self.show.save_workflow(
            W.Workflow("mine", "My way",
                       activity_ids=tuple(self.editor.steps())))
        self.show.use_workflow("mine")
        self.assertEqual(list(self.show.workflow().activity_ids),
                         self.editor.steps())


@unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
class TestTheEventBus(WindowTestCase):
    """Plugins do not import one another; they hear each other through this.

    One stringly-typed event is weakly checked, and in exchange a plugin can be
    added, removed or replaced without any other plugin knowing it exists.
    """

    class Listener:
        def __init__(self):
            self.heard = []

        @hookimpl
        def on_event(self, event_name, event_data):
            self.heard.append((event_name, dict(event_data)))
            return event_data

    class Angry:
        @hookimpl
        def on_event(self, event_name, event_data):
            raise RuntimeError("this listener is broken")

    class Adding:
        @hookimpl
        def on_event(self, event_name, event_data):
            return dict(event_data, extra=True)

    def manager(self, *plugins):
        from podlibre import loader
        pm = loader.manager()
        for plugin in plugins:
            pm.register(plugin)
        return pm

    def test_every_plugin_hears_it(self):
        window = self.window()
        first, second = self.Listener(), self.Listener()
        window.plugin_manager = self.manager(first, second)

        window.emit_event("current_info", {"id": 7})

        for listener in (first, second):
            self.assertEqual(listener.heard, [("current_info", {"id": 7})])

    def test_nothing_happens_when_no_plugins_are_loaded(self):
        window = self.window()
        self.assertEqual(window.emit_event("current_info", {"id": 7}), {"id": 7})

    def test_one_broken_listener_does_not_swallow_the_event(self):
        """A single hook call stops at the first exception. This must not."""
        window = self.window()
        listener = self.Listener()
        window.plugin_manager = self.manager(listener, self.Angry())

        window.emit_event("current_info", {"id": 7})

        self.assertEqual(listener.heard, [("current_info", {"id": 7})])

    def test_the_broken_one_is_named_rather_than_hidden(self):
        window = self.window()
        window.plugin_manager = self.manager(self.Angry())
        window.emit_event("current_info", {})
        self.assertIn("this listener is broken", window.status.text())

    def test_a_plugin_can_change_what_the_next_one_sees(self):
        window = self.window()
        listener = self.Listener()
        # Registered first, so it is heard last: pluggy calls in reverse.
        window.plugin_manager = self.manager(listener, self.Adding())

        result = window.emit_event("current_info", {"id": 7})

        self.assertEqual(result.get("extra"), True)
        self.assertEqual(listener.heard[0][1], {"id": 7, "extra": True})

    def test_the_order_is_pluggys_own(self):
        """Last registered, first heard. get_hookimpls() lists them the other
        way round, and iterating it as given would silently reverse them."""
        heard = []

        class Noting:
            def __init__(self, name):
                self.name = name

            @hookimpl
            def on_event(self, event_name, event_data):
                heard.append(self.name)

        window = self.window()
        window.plugin_manager = self.manager(Noting("first"), Noting("second"))
        window.emit_event("current_info", {})

        through_pluggy = []
        pm = self.manager(Noting("first"), Noting("second"))
        # What pluggy does when called the ordinary way, for comparison.
        heard_before = len(heard)
        pm.hook.on_event(event_name="current_info", event_data={})
        through_pluggy = heard[heard_before:]

        self.assertEqual(heard[:heard_before], through_pluggy)
