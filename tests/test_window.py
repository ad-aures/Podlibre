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
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSettings, QSize, Qt       # noqa: E402
from PySide6.QtGui import QShortcut                           # noqa: E402
from PySide6.QtTest import QTest                              # noqa: E402
from PySide6.QtWidgets import (QFrame, QLabel, QMenu,             # noqa: E402
                               QApplication, QPushButton, QWidget)

from podlibre import fields as F                              # noqa: E402
from podlibre import i18n, workflow as W                      # noqa: E402
from podlibre.commands import Registry                        # noqa: E402
from podlibre.library import Library                          # noqa: E402
from podlibre.show import Show                                # noqa: E402
from podlibre.tasks import TaskRegistry                       # noqa: E402
from podlibre import log as L                                 # noqa: E402
from podlibre import workflow as W
import podlibre.__main__
from unittest import mock
from podlibre.ui import icons
from podlibre.ui.screens import Step, WorkflowEditor
from PySide6.QtWidgets import QInputDialog
from podlibre.ui.window import MainWindow

#: A workflow somebody made, with every episode activity in it: the ones a
#: bundled plugin serves and the ones nothing does.
EVERY_STEP = W.Workflow(
    "every", "Every step",
    activity_ids=tuple(activity.id for activity in W.BUILTIN_ACTIVITIES
                       if activity.scope == W.SCOPE_EPISODE))

HAVE_PLUGGY = importlib.util.find_spec("pluggy") is not None
if HAVE_PLUGGY:
    from podlibre.loader import hookimpl
else:                                   # so the class bodies below still parse
    def hookimpl(function):
        return function                     # noqa: E402

LOCALES = os.path.join(ROOT, "locales")


def widgets_in(layout) -> list:
    """What a layout holds, in order. Two of these tests are about an
    arrangement rather than about any one widget in it."""
    return [layout.itemAt(n).widget() for n in range(layout.count())]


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
        # Registered first, so it runs after every other cleanup.
        self.addCleanup(self.delete_what_was_left)
        i18n.set_language(LOCALES, "en")
        QSettings().clear()
        self.tmp = tempfile.mkdtemp(prefix="podlibre-win-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.library = Library(os.path.join(self.tmp, "library.json"))
        self.tasks = TaskRegistry()

    def workflow_rows(self):
        """The phases of a one-episode show, for the screens that draw them.

        Every step served by something, so these test the drawing rather
        than what is installed. A class
        wanting different rows -- another workflow, nothing installed --
        still writes its own `rows()`.
        """
        show = Show.create(os.path.join(self.tmp, "S"), "S")
        self.addCleanup(show.close)
        episode = show.add_episode("E")
        return W.phase_progress(EVERY_STEP, self.everything(),
                                W.Context(show, episode.id),
                                {"everything"})

    def everything(self) -> dict:
        """The shipped activities, each with a plugin behind it."""
        return W.registry([
            W.Activity(activity.id, activity.scope, activity.phase,
                       provides=("everything",), complete=activity.complete,
                       icon=activity.icon)
            for activity in W.BUILTIN_ACTIVITIES if not activity.shell])

    def sidebar_labels(self, window) -> list:
        """What the sidebar says, top to bottom."""
        return [b.text() for b in window.sidebar.findChildren(QPushButton)]

    def typed(self, window, text: str) -> None:
        """Type into the Prompt, as a user does.

        `setText` is not typing: the field tells the list what to find
        through `textEdited`, which Qt emits for a person and not for a
        program, and a test that set the text silently tested nothing.
        """
        window.open_palette()
        window.header.prompt.clear()
        QTest.keyClicks(window.header.prompt, text)

    def sidebar_entry(self, window, label: str):
        """The row with that label, which is how a test clicks one."""
        return [b for b in window.sidebar.findChildren(QPushButton)
                if b.text() == label][0]

    # -- the home page, which four classes below read ---------------------
    def cards(self, window) -> list:
        """The podcast cards. A card is a button with a layout inside it,
        so what it says is in labels rather than in the button's own
        text."""
        return [button
                for button in window.home_page.findChildren(QPushButton)
                if button.objectName() == "HomeCard"]

    def lines(self, card) -> list:
        """What one card says, top to bottom."""
        return [label.text() for label in card.findChildren(QLabel)
                if label.text()]

    def card_named(self, window, name: str):
        """The one card with that name on it."""
        card, = [one for one in self.cards(window)
                 if name in self.lines(one)]
        return card

    def cover(self, card):
        """The picture on a card: the one label with no words on it."""
        label, = [one for one in card.findChildren(QLabel)
                  if not one.text() and one.pixmap() is not None
                  and not one.pixmap().isNull()]
        return label.pixmap()

    def tools(self, card) -> list:
        """The small buttons in a card's corner, left to right.

        A podcast's card carries three -- a plus, the pin and the cross --
        and an episode's two, since an episode has no episodes of its own.
        """
        from PySide6.QtWidgets import QToolButton

        return [button for button in card.findChildren(QToolButton)
                if button.objectName() == "CardTool"]

    def pin_and_cross(self, card):
        """The two every card has, which are the last two in the corner
        whatever else is beside them."""
        pin, cross = self.tools(card)[-2:]
        return pin, cross

    def glyph(self, mark):
        """What one mark is actually drawing, as an image to compare."""
        from PySide6.QtCore import QSize

        return mark.icon().pixmap(QSize(32, 32)).toImage()

    def marks(self, card) -> list:
        """A card's step marks, in the workflow's order.

        Buttons rather than labels: pressing one opens that step.
        """
        from PySide6.QtWidgets import QToolButton

        return [button for button in card.findChildren(QToolButton)
                if button.objectName() == "CardStep"]

    def tearDown(self):
        i18n.set_language(LOCALES, "en")

    def delete_what_was_left(self) -> None:
        """Carry out the `deleteLater` each test asked for.

        No event loop runs here, so nothing else does: every window stayed
        alive, and a test restyling the application restyled all of them --
        half a minute a test by the end of the module.
        """
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def window(self, with_show: bool = False) -> MainWindow:
        if with_show:
            self.library.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        window = MainWindow(Registry(), library=self.library, tasks=self.tasks)
        self.addCleanup(window.deleteLater)
        return window


class TestWhatIsReachable(WindowTestCase):
    def test_every_screen_has_a_page(self):
        window = self.window()
        for key in ("home", "shows", "workflow"):
            self.assertIn(key, window.pages, key)

    def test_and_the_drawer_has_what_you_only_glance_at(self):
        """What is running, what is wrong and what has been said: three
        things you look at without leaving the work, so they are tabs at the
        foot of the window rather than screens that take the work away."""
        window = self.window()
        for key in ("tasks", "errors", "log"):
            self.assertIn(key, window.panel.tabs(), key)
            self.assertNotIn(key, window.pages, key)

    def test_and_settings_is_a_page_of_its_own(self):
        """What Podlibre looks like, what language it speaks and what is
        plugged into it: a screen to read and change, not a glance."""
        window = self.window()
        self.assertIn("settings", window.pages)
        self.assertNotIn("settings", window.panel.tabs())

    def test_each_page_can_be_shown(self):
        window = self.window()
        for key in window.pages:
            window.show_page(key)
            self.assertIs(window.stack.currentWidget(), window.pages[key], key)

    def test_an_empty_library_opens_on_welcome(self):
        """A list of nothing is a worse first impression than a sentence."""
        window = self.window()
        self.assertIs(window.stack.currentWidget(), window.pages["home"])

    def test_it_opens_on_home_whatever_is_in_the_library(self):
        """Home is the podcasts you were last in when there are any, and
        where to start when there are none: one page, either way."""
        for library in (True, False):
            window = self.window(with_show=library)
            self.assertIs(window.stack.currentWidget(),
                          window.pages["home"], f"library: {library}")

    def test_the_sidebar_lists_the_library(self):
        window = self.window(with_show=True)
        labels = [b.text() for b in window.sidebar.findChildren(QPushButton)]
        self.assertIn("Ondes Courtes", labels)


class TestTheSidebar(WindowTestCase):
    def test_it_starts_open(self):
        # The column, not the podcast list inside it: the sidebar is a
        # stack now -- the podcasts, or the sections of Settings -- and the
        # width that slides shut belongs to the stack.
        self.assertEqual(self.window().sidebars.maximumWidth(),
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
        self.assertEqual(self.window().sidebars.maximumWidth(), 0)

    def test_it_can_be_closed_without_being_remembered(self):
        """So a screenshot or a test does not change what the user chose."""
        window = self.window()
        window.toggle_sidebar(remember=False)
        self.assertIsNone(QSettings().value("ui/sidebar"))


class TestTheWindowsOwnCorners(WindowTestCase):
    """Cut round, and cut smoothly.

    They were cut with a mask, which is one bit per pixel: the curve came
    out as a staircase, and at 1.25x or 1.5x a staircase is what you see.
    The wedges are rubbed out with an antialiased brush instead, so the
    half-covered pixels along the edge keep half their alpha -- which is the
    whole of what makes a curve look like one.
    """

    def drawn(self, window) -> "QImage":
        from PySide6.QtGui import QImage
        from podlibre import paths as _paths
        from podlibre.ui import theme as theming

        # The sheet is what paints a background at all: with none, every
        # pixel of the window is transparent and its corners say nothing.
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.app.setStyleSheet(theming.stylesheet(
            theming.discover(_paths.THEMES)["light"], 10.0))
        window.resize(900, 600)
        window.round_the_corners()
        # Premultiplied alpha, because what is asked of it is how much of
        # each pixel survived the erasing.
        image = QImage(window.size(),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        window.render(image)
        return image

    def corners(self, image) -> list:
        """The alpha of the outermost pixel of each corner."""
        right, bottom = image.width() - 1, image.height() - 1
        return [image.pixelColor(x, y).alpha() for x, y in
                ((0, 0), (right, 0), (0, bottom), (right, bottom))]

    def edge(self, image) -> list:
        """The alpha down the left-hand side of the top-left corner."""
        return [image.pixelColor(0, y).alpha()
                for y in range(MainWindow.CORNER + 1)]

    def test_all_four_are_cut_away(self):
        self.assertEqual(self.corners(self.drawn(self.window())),
                         [0, 0, 0, 0])

    def test_and_the_edge_is_antialiased_rather_than_a_staircase(self):
        """A mask could only answer 0 or 255. Anything in between is a
        pixel the curve passes through."""
        between = [a for a in self.edge(self.drawn(self.window()))
                   if 0 < a < 255]
        self.assertGreaterEqual(len(between), 3, self.edge(
            self.drawn(self.window())))

    def test_the_alpha_climbs_towards_the_straight_edge(self):
        """Down the side of the curve and not in and out of it, which is
        what a polygon approximation gave."""
        alphas = self.edge(self.drawn(self.window()))
        self.assertEqual(alphas, sorted(alphas))
        self.assertEqual(alphas[-1], 255)

    def test_a_thin_line_runs_round_the_window(self):
        """With no frame and no shadow, a window on a ground of its own
        colour has no edge at all."""
        from podlibre.ui import icons

        image = self.drawn(self.window())
        line = icons.ink(token="line")
        right, bottom = image.width() - 1, image.height() - 1
        for x, y in ((0, bottom // 2), (right, bottom // 2),
                     (right // 2, 0), (right // 2, bottom)):
            self.assertEqual(image.pixelColor(x, y).name(), line, (x, y))
        self.assertNotEqual(image.pixelColor(1, bottom // 2).name(), line,
                            "the line is more than one pixel wide")



class TestTheGripInTheCorner(WindowTestCase):
    """A window with no frame has no corner to pull, so it is given one.

    Qt's own grip is three diagonal scratches drawn by the style, in ink no
    theme chose. These are the window's own dots, and they are pinned to the
    corner rather than carried at the end of the status row -- the row is
    twelve pixels in from the edge and five up from the foot, which left
    them floating inside the corner rather than sitting in it.
    """

    def shown(self) -> MainWindow:
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        return window

    def inset(self, window) -> tuple:
        """How far the grip is from the two edges it belongs to."""
        grip, handle = window.panel._grip, window.panel.handle
        return (handle.width() - grip.geometry().right() - 1,
                handle.height() - grip.geometry().bottom() - 1)

    def test_it_sits_in_the_corner_of_the_window(self):
        window = self.shown()
        edge = window.panel.GRIP_EDGE
        self.assertEqual(self.inset(window), (edge, edge))

    def test_and_stays_there_when_the_window_is_resized(self):
        window = self.shown()
        window.resize(700, 520)
        QApplication.processEvents()
        edge = window.panel.GRIP_EDGE
        self.assertEqual(self.inset(window), (edge, edge))

    def test_the_row_keeps_its_room_so_nothing_runs_under_it(self):
        """It is not in the row any more, and a status line that ran under
        the dots would be worse than one that stops short of them."""
        window = self.shown()
        row = window.panel._along
        last = row.itemAt(row.count() - 1)
        self.assertIsNone(last.widget())
        self.assertEqual(last.sizeHint().width(), window.panel._grip.width())

    def test_and_gives_it_back_when_the_drawer_takes_the_grip_away(self):
        window = self.shown()
        window.open_panel("errors")
        row = window.panel._along
        last = row.itemAt(row.count() - 1)
        self.assertIs(last.widget(), window.panel._close)

    def painted(self, grip):
        from PySide6.QtGui import QImage

        image = QImage(grip.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        grip.render(image)
        return image

    def test_the_dots_are_the_themes_own_quietest_ink(self):
        """Qt's grip is drawn by the style, in whatever the palette says,
        which on the dark theme is a scratch nobody can see -- and text ink
        in the corner of every window is a smudge the eye goes back to."""
        from podlibre.ui import theme as theming

        window = self.shown()
        grip = window.panel._grip
        drawn = self.painted(grip)
        corner = drawn.pixelColor(grip.width() - grip.INSET - 2,
                                  grip.height() - grip.INSET - 2)
        self.assertEqual(corner.name(), theming.in_force().colours["line"])

    def test_and_there_are_six_of_them_in_a_triangle(self):
        """Three along the bottom, then two, then one: the shape every grip
        has had, without the scratches."""
        from podlibre.ui import theme as theming

        window = self.shown()
        grip = window.panel._grip
        drawn = self.painted(grip)
        quiet = theming.in_force().colours["line"]
        rows = [sum(1 for x in range(drawn.width())
                    if drawn.pixelColor(x, y).name() == quiet)
                for y in range(drawn.height())]
        # Counted by the rows that have any ink in them at all: a dot is a
        # few pixels across, so the count per row is the dots in it.
        inked = [count for count in rows if count]
        self.assertEqual(len(inked), grip.DEEP * 2, rows)

    def test_a_shade_stronger_under_the_pointer(self):
        """It is a handle, not a thing to read: quiet until it is wanted."""
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QEnterEvent

        window = self.shown()
        grip = window.panel._grip
        faint = grip.ink().name()
        QApplication.sendEvent(grip, QEnterEvent(QPointF(5, 5), QPointF(5, 5),
                                                 QPointF(5, 5)))
        self.assertNotEqual(grip.ink().name(), faint)
        QApplication.sendEvent(grip, QEvent(QEvent.Type.Leave))
        self.assertEqual(grip.ink().name(), faint)


class TestHowLargeTheWindowWasLeft(WindowTestCase):
    """A window dragged to the size somebody wants it should be that size
    the next time they open it.

    Qt's own blob rather than a width and a height: it carries where the
    window was and which screen it was on, and half an answer -- the right
    size on the wrong monitor -- is worse than none.
    """

    def on_screen(self) -> MainWindow:
        """A window Qt will send resize events to: a hidden one is told its
        size and hears nothing about it until it is shown."""
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        self.pump()
        return window

    def pump(self) -> None:
        QApplication.processEvents()

    def asked_for(self) -> int:
        """The width a first run opens at on this machine: the screen may
        have less room than Podlibre asks for, and the offscreen platform
        reports 800."""
        screen = QApplication.primaryScreen()
        if screen is None:
            return MainWindow.WANTED[0]
        return min(MainWindow.WANTED[0], screen.availableGeometry().width())

    def test_a_first_run_opens_at_the_size_podlibre_asks_for(self):
        self.assertEqual(self.window().size().width(), self.asked_for())

    def test_closing_writes_down_how_it_was_left(self):
        from podlibre.ui.recents import GEOMETRY

        window = self.window()
        window.resize(640, 480)
        window.close()
        self.assertTrue(QSettings().value(GEOMETRY))

    def test_and_the_next_one_opens_at_it(self):
        window = self.window()
        window.resize(640, 480)
        window.close()
        self.assertEqual(self.window().size(), window.size())

    def test_quitting_writes_it_down_too(self):
        """`QApplication.quit` sends no close event, so Ctrl+Q, the Prompt
        and the menu -- every way out but the window manager's -- would
        each have thrown the size away on the way past."""
        from podlibre.ui.recents import GEOMETRY

        window = self.window()
        window.resize(640, 480)
        with mock.patch.object(QApplication, "quit") as quit_called:
            window.quit()
        self.assertTrue(quit_called.called)
        self.assertTrue(QSettings().value(GEOMETRY))

    def test_and_every_way_out_goes_through_it(self):
        """Three call sites used to quit the application directly."""
        window = self.window()
        quits = [action for action in window.menu().actions()
                 if action.text() == i18n.t("command.quit")]
        self.assertEqual(len(quits), 1)
        with mock.patch.object(window, "quit") as asked:
            quits[0].trigger()
        self.assertTrue(asked.called)

    def test_a_settings_file_full_of_nonsense_opens_at_the_usual_size(self):
        """It is a text file somebody can edit, and a window that refuses to
        open is worse than one that forgot where it was."""
        from podlibre.ui.recents import GEOMETRY

        QSettings().setValue(GEOMETRY, "not a geometry at all")
        self.assertEqual(self.window().size().width(), self.asked_for())

    def test_the_default_size_is_what_a_reset_goes_back_to(self):
        window = self.window()
        window.resize(640, 480)
        window.default_size()
        self.assertEqual(window.size().width(), self.asked_for())

    def test_and_a_maximised_window_is_let_go_first(self):
        """Resizing a maximised window does nothing at all: the window
        manager is holding it."""
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        window.showMaximized()
        QApplication.processEvents()
        if not window.isMaximized():
            self.skipTest("this platform does not maximise")
        window.default_size()
        QApplication.processEvents()
        self.assertFalse(window.isMaximized())

    def test_a_maximised_one_is_given_its_size_before_it_is_let_go(self):
        """Letting a held window go restores the normal geometry it kept,
        so the size has to be set while it is still held. Setting it
        afterwards is a race the window manager wins: on Wayland the change
        of state arrives first and the geometry it chose arrives second, so
        the window went straight back to the size it had before -- a reset
        that looked like it did nothing.

        Every state is cleared rather than only maximised and full screen,
        because `isMaximized()` is false for a window snapped against an
        edge and a resize on one of those is refused.
        """
        from PySide6.QtCore import Qt

        window = self.window()
        window.resize(900, 700)
        when_let_go = []
        with mock.patch.object(MainWindow, "windowState",
                               return_value=Qt.WindowState.WindowMaximized), \
                mock.patch.object(
                    MainWindow, "setWindowState",
                    side_effect=lambda state: when_let_go.append(
                        window.size().width())):
            window.default_size()
        self.assertEqual(when_let_go, [self.asked_for()],
                         "the window was let go before it had its size")

    def test_a_window_manager_that_answers_with_another_size_is_asked_again(self):
        """A compositor answers a resize with a geometry of its own, and
        the one Mutter sends after a modal dialog closes carries the size
        the window had before -- so the reset's size was applied and undone
        a frame later, with Qt reporting all along that it had taken. The
        answer is to ask again once that answer has arrived.
        """
        window = self.on_screen()
        window.resize(900, 700)
        self.pump()
        window.default_size()
        self.pump()
        # What the window manager sends a frame later: the old size back.
        window.resize(900, 700)
        self.pump()
        self.assertEqual(window.size().width(), self.asked_for())

    def test_but_only_once_so_the_hand_on_the_edge_wins(self):
        """A window that argues with somebody dragging it is worse than one
        that opens at the wrong size."""
        window = self.on_screen()
        window.default_size()
        self.pump()
        window.resize(900, 700)             # the window manager's answer
        self.pump()
        window.resize(820, 640)             # and now the user
        self.pump()
        self.assertEqual(window.size(), QSize(820, 640))

    def test_and_not_at_all_once_the_moment_has_passed(self):
        """The window is the user's again a second later."""
        window = self.on_screen()
        window.default_size()
        self.pump()
        window._stop_insisting()
        window.resize(900, 700)
        self.pump()
        self.assertEqual(window.size(), QSize(900, 700))

    def test_and_one_that_is_not_maximised_is_simply_resized(self):
        window = self.window()
        window.resize(900, 700)
        window.default_size()
        self.assertEqual(window.size().width(), self.asked_for())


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
        self.typed(window, "trans")
        # The last row is what to do with a line that is none of these: ask
        # it, or a word about what would make asking work.
        self.assertEqual(window.palette.results.count(), 2)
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
        self.typed(window, "zzzz")
        window.palette.accept()        # must not raise on an empty list


class TestWhatTheFieldFinds(WindowTestCase):
    """Features and content in one list: the pages and the actions, the
    podcasts in the library, and the episodes of the one that is open.

    It searched the commands and the open podcast's episodes, which left the
    two things somebody is most likely to type unreachable: the name of
    another podcast, and the name of a page.
    """

    def launcher(self):
        import podlibre.__main__ as launcher

        return launcher

    def ready(self, *names):
        """A window with the real commands, and a library of *names*."""
        window = self.window()
        self.launcher().build_registry(window)
        for name in names:
            path = os.path.join(self.tmp, name)
            Show.create(path, name).close()
            window.library.add(path, name)
        window.palette.find_shows = (
            lambda query: self.launcher().find_shows(window.library, query))
        return window

    def rows(self, window, query: str) -> list:
        """``[(what it says, what kind of thing it is), …]``."""
        window.open_palette()
        window.palette.refresh(query)
        results = window.palette.results
        return [(results.item(n).text().split("      ")[0],
                 results.item(n).data(window.palette.KIND))
                for n in range(results.count())]

    def said(self, window, query: str) -> list:
        return [text for text, kind in self.rows(window, query) if kind]

    def test_the_home_page_is_findable(self):
        """It is the page everything starts from and the field could not
        reach it: there was no command for it at all."""
        window = self.ready()
        self.assertIn(i18n.t("command.home"), self.said(window, "home"))

    def test_and_so_are_settings_and_the_documentation(self):
        window = self.ready()
        self.assertIn(i18n.t("command.settings"),
                      self.said(window, "settings"))
        self.assertIn(i18n.t("command.help"), self.said(window, "doc"))

    def test_the_documentation_answers_to_help_as_well_as_to_its_name(self):
        """The word somebody types is not always the word on the thing."""
        window = self.ready()
        self.assertIn(i18n.t("command.help"), self.said(window, "help"))

    def test_a_podcast_in_the_library_is_findable_by_name(self):
        window = self.ready("Ondes Courtes", "Transfert")
        self.assertEqual(self.said(window, "ondes"), ["Ondes Courtes"])

    def test_and_choosing_it_opens_it(self):
        window = self.ready("Ondes Courtes")
        asked = []
        window.palette.show_chosen.connect(asked.append)
        self.rows(window, "ondes")
        window.palette.accept()
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_a_podcast_beats_a_command_its_letters_are_scattered_in(self):
        """*Les Pieds sur Terre* sat under five commands with p, i, e, d and
        s somewhere in them, which is search nobody would use twice."""
        window = self.ready("Les Pieds sur Terre")
        self.assertEqual(self.said(window, "pieds"), ["Les Pieds sur Terre"])

    def test_the_groups_are_named_when_there_is_more_than_one(self):
        window = self.ready("Ondes Courtes")
        found = self.rows(window, "o")
        headings = [text for text, kind in found if kind is None]
        self.assertIn(i18n.t("palette.shows").upper(), headings)
        self.assertIn(i18n.t("palette.commands").upper(), headings)

    def test_and_not_when_there_is_only_one(self):
        window = self.ready("Ondes Courtes")
        found = self.rows(window, "ondes")
        self.assertEqual([text for text, kind in found if kind is None],
                         [i18n.t("prompt.nothing_answers")])


class TestTheWorkflowScreen(WindowTestCase):
    def rows(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        return W.phase_progress(EVERY_STEP, W.registry(), context,
                                installed={"local_audio"})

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
        # Podcast, the step the episode is reached through, the episode,
        # then the step opening an episode lands on.
        self.assertEqual(window.header.trail()[:3],
                         ["Show", i18n.t("activity.episodes.title"), "Pilot"])
        self.assertEqual(window.workflow_page.title.text(), "Pilot")

    def test_a_step_nothing_serves_says_so_rather_than_doing_nothing(self):
        window = self.window()
        window.remember_activities({})
        window._open_activity("edit_audio")
        self.assertEqual(window.status.text(), i18n.t("workflow.needs_plugin"))

    def test_a_step_with_a_plugin_opens_it(self):
        window = self.window()
        window.mount_page("mine", window.workflow_page)
        window.remember_activities({"edit_audio": "mine"})
        window._open_activity("edit_audio")
        self.assertIs(window.stack.currentWidget(), window.pages["mine"])


class TestTheTasksScreen(WindowTestCase):
    def test_it_shows_what_is_running(self):
        task = self.tasks.start("Transcribing", total=10, owner="transcription")
        self.tasks.progress(task.id, 6)
        window = self.window()
        window.tasks_page.refresh()
        text = " ".join(l.text() for l in
                        window.tasks_page.findChildren(QLabel))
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
        text = " ".join(l.text() for l in
                        window.tasks_page.findChildren(QLabel))
        self.assertIn(i18n.t("tasks.nothing"), text)


class TestATaskSaysWhenAndHowLong(WindowTestCase):
    """"Running" with no numbers beside it is the same card whether the work
    started four seconds or four minutes ago, and how slow a slow export is
    being is the whole question.
    """

    def drawn(self, window) -> str:
        return " ".join(label.text()
                        for label in window.tasks_page.findChildren(QLabel))

    def test_it_says_when_it_started(self):
        import time

        task = self.tasks.start("Exporting", total=10)
        window = self.window()
        window.tasks_page.refresh()
        self.assertIn(time.strftime("%H:%M:%S", time.localtime(task.began)),
                      self.drawn(window))

    def test_and_how_long_it_has_been_going(self):
        task = self.tasks.start("Exporting", total=10)
        task.started_at -= 92
        window = self.window()
        window.tasks_page.refresh()
        self.assertIn(i18n.t("tasks.elapsed", duration="1:32"),
                      self.drawn(window))

    def test_a_finished_one_says_how_long_it_took(self):
        """A number that goes on growing after the work is over is not a
        duration."""
        task = self.tasks.start("Exporting", total=10)
        task.started_at -= 92
        self.tasks.finish(task.id)
        window = self.window()
        window.tasks_page.refresh()
        self.assertIn(i18n.t("tasks.took", duration="1:32"),
                      self.drawn(window))

    def later(self, task, seconds: float):
        """The clock moved on, without a test that waits for it."""
        return mock.patch("podlibre.tasks.time.monotonic",
                          return_value=task.started_at + seconds)

    def test_while_it_runs_the_time_keeps_counting(self):
        task = self.tasks.start("Exporting")
        with self.later(task, 500):
            self.assertAlmostEqual(task.elapsed, 500, delta=1)

    def test_and_stops_when_the_work_does(self):
        task = self.tasks.start("Exporting")
        self.tasks.finish(task.id)
        self.assertIsNotNone(task.ended_at)
        with self.later(task, 500):
            self.assertLess(task.elapsed, 1,
                            "it went on counting after the work had finished")

    def test_finishing_it_twice_does_not_stretch_it(self):
        """`finish` is called by the registry's own thread and by whatever
        the work did; only the first of them is when it ended."""
        task = self.tasks.start("Exporting")
        self.tasks.finish(task.id)
        ended = task.ended_at
        with self.later(task, 500):
            self.tasks.finish(task.id, error="late")
        self.assertEqual(task.ended_at, ended)

    def test_the_start_is_kept_on_both_clocks(self):
        """A monotonic reading is seconds since nothing in particular, so it
        cannot be written down as a time of day; a wall clock can be set
        backwards, so it cannot measure a duration."""
        import time

        task = self.tasks.start("Exporting")
        self.assertAlmostEqual(task.began, time.time(), delta=5)

    def test_the_elapsed_time_moves_while_nothing_reports_progress(self):
        """Work that reports no progress reports nothing at all, and a clock
        that only moves when it does is a stopped clock."""
        window = self.window()
        window.open_panel("tasks")
        task = self.tasks.start("Exporting")
        task.started_at -= 92
        window.tasks_page._tick()
        self.assertIn(i18n.t("tasks.elapsed", duration="1:32"),
                      self.drawn(window))


class TestEveryButtonCarriesAnIcon(WindowTestCase):
    """A button that is only a word has to be read; one with a mark beside it
    is recognised.

    Two kinds are deliberately bare, and named here so that leaving them so
    is a decision rather than something nobody noticed. The crumbs in the
    trail are a path of names, and the last part of a trail is not a button
    at all -- half a row of marks is worse than none. The pills in
    Preferences are the options of one question, where the same mark six
    times over says nothing about which language is which. A card on the
    home page is a button only by construction: what is on it is a picture
    and four lines, and the picture is the mark.
    """

    #: By object name. These are the ones that stay words.
    BARE = ("Crumb", "HomeCard")

    def unmarked(self, root) -> list:
        from PySide6.QtWidgets import QToolButton

        found = []
        for kind in (QPushButton, QToolButton):
            for button in root.findChildren(kind):
                if button.objectName() in self.BARE:
                    continue
                # The sidebar paints its own, in the ink of the row it is in.
                if button.icon().isNull() and not button.property("mark"):
                    found.append(button.text() or
                                 f"<{button.objectName() or 'unnamed'}>")
        return found

    def test_on_every_page_the_window_builds(self):
        window = self.window(with_show=True)
        for key in window.pages:
            window.show_page(key)
            self.assertEqual(self.unmarked(window.pages[key]), [], key)

    def test_in_the_header_the_sidebar_and_the_drawer(self):
        window = self.window(with_show=True)
        window.refresh_sidebar()
        for part in (window.header, window.sidebar, window.panel.handle):
            self.assertEqual(self.unmarked(part), [],
                             part.objectName() or type(part).__name__)

    def test_and_on_what_the_drawer_holds(self):
        window = self.window(with_show=True)
        window.errors_page.set_missing(
            [((F.SHOW, 1, "language"), "Ondes · Language")])
        self.tasks.start("Exporting", total=10)
        for tab in window.panel.tabs():
            window.open_panel(tab)
            self.assertEqual(self.unmarked(window.panel.stack.currentWidget()),
                             [], tab)

    def test_the_sidebar_marks_each_kind_of_row(self):
        """A list for the library, a podcast for a show, a ribbon for a
        bookmark."""
        from podlibre.ui.window import _SidebarButton

        window = self.window(with_show=True)
        window.refresh_sidebar()
        marks = {b.text(): b.property("mark")
                 for b in window.sidebar.findChildren(_SidebarButton)}
        self.assertEqual(marks.get("All shows"), "listing")
        self.assertEqual(marks.get("Ondes Courtes"), "microphone")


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
        self.typed(window, "micros")
        self.assertIn("Micros de poche", self.rows(window))

    def test_commands_are_still_offered(self):
        window = self.palette_with(self.show_with_episodes("Pilot"))
        self.typed(window, "tasks")
        self.assertIn("Go to Tasks", self.rows(window))

    def test_choosing_an_episode_reports_which_one(self):
        show = self.show_with_episodes("Le son du silence", "Micros de poche")
        window = self.palette_with(show)
        chosen = []
        window.palette.episode_chosen.connect(chosen.append)

        self.typed(window, "micros")
        window.palette.accept()

        wanted = [e.id for e in show.episodes() if e.title == "Micros de poche"]
        self.assertEqual(chosen, wanted)
        self.assertTrue(window.palette.isHidden())

    def test_a_heading_can_never_be_chosen(self):
        """Arrow keys step over headings; Enter on one must do nothing."""
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import QEvent

        window = self.palette_with(self.show_with_episodes("Pilot", "Second"))
        self.typed(window, "")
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
        self.typed(window, "silence")        # matches no command
        results = window.palette.results
        said = [results.item(n).text() for n in range(results.count())]
        self.assertEqual(said, ["Le son du silence",
                                i18n.t("prompt.nothing_answers")])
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


class TestBookmarksInTheCorner(WindowTestCase):
    """The list under the button in the top corner, where a browser keeps
    them. Down the sidebar they competed for height with the podcasts.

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
        return window

    def opened(self, window):
        """The list as the button leaves it: filled, and on screen."""
        window.open_bookmarks()
        self.addCleanup(window.bookmarks.hide)
        return window.bookmarks

    def rows(self, window) -> list:
        listing = self.opened(window)._list
        return [listing.item(n) for n in range(listing.count())]

    def test_they_are_listed(self):
        window = self.window_showing(self.show_with_bookmarks())
        said = [item.text() for item in self.rows(window)]
        self.assertIn("Pickup to re-record", said)
        self.assertIn("Finish the edit", said)

    def test_the_sidebar_does_not_list_them_any_more(self):
        window = self.window_showing(self.show_with_bookmarks())
        window.refresh_sidebar()
        self.assertNotIn("Finish the edit", self.sidebar_labels(window))
        self.assertNotIn(i18n.t("nav.bookmarks"), self.sidebar_labels(window))

    def test_with_none_it_says_so_and_cannot_be_chosen(self):
        window = self.window()
        row, = self.rows(window)
        self.assertEqual(row.text(), i18n.t("nav.no_bookmarks"))
        self.assertFalse(row.flags() & Qt.ItemFlag.ItemIsEnabled)

    def test_choosing_one_reports_which(self):
        show = self.show_with_bookmarks()
        window = self.window_showing(show)
        chosen = []
        window.bookmark_chosen.connect(chosen.append)

        wanted = [b for b in show.bookmarks() if b.label == "Finish the edit"][0]
        listing = self.opened(window)._list
        row, = [item for item in self.rows(window)
                if item.text() == "Finish the edit"]
        listing.itemClicked.emit(row)
        self.assertEqual(chosen, [wanted.id])

    def test_and_the_list_goes_away_behind_you(self):
        show = self.show_with_bookmarks()
        window = self.window_showing(show)
        listing = self.opened(window)._list
        listing.itemClicked.emit(self.rows(window)[0])
        self.assertFalse(window.bookmarks.isVisible())

    def test_removing_one_reports_which(self):
        show = self.show_with_bookmarks()
        window = self.window_showing(show)
        removed = []
        window.bookmark_removed.connect(removed.append)

        listing = self.opened(window)._list
        row, = [item for item in self.rows(window)
                if item.text() == "Finish the edit"]
        listing.setCurrentItem(row)
        window.bookmarks._forget.click()
        wanted = [b for b in show.bookmarks() if b.label == "Finish the edit"][0]
        self.assertEqual(removed, [wanted.id])

    def test_a_row_is_picked_from_the_start_so_remove_knows_which(self):
        """It opens on the first, which is what lets the keyboard alone walk
        it: down to the one you want, Enter to go there."""
        window = self.window_showing(self.show_with_bookmarks())
        listing = self.opened(window)
        self.assertEqual(listing._list.currentRow(), 0)
        self.assertTrue(listing._forget.isEnabled())

    def test_but_there_is_nothing_to_remove_when_there_are_none(self):
        """A button that acts on "whichever is picked" with nothing to pick
        is a button that does nothing when pressed."""
        window = self.window()
        self.assertFalse(self.opened(window)._forget.isEnabled())

    def test_a_moment_says_where_it_points(self):
        """A list of bare labels stops meaning anything after a dozen."""
        window = self.window_showing(self.show_with_bookmarks())
        row, = [item for item in self.rows(window)
                if item.text() == "Pickup to re-record"]
        self.assertIn("Le son du silence", row.toolTip())
        self.assertIn("1:32", row.toolTip())

    def test_a_show_that_cannot_be_read_still_opens_the_list(self):
        window = self.window()

        def angry():
            raise sqlite3.OperationalError("database is locked")

        window.find_bookmarks = angry
        row, = self.rows(window)            # must not raise
        self.assertEqual(row.text(), i18n.t("nav.no_bookmarks"))

    def test_the_window_remembers_which_episode_is_on_screen(self):
        """So "bookmark this episode" knows what "this" is."""
        window = self.window()
        self.assertIsNone(window.current_episode)
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(EVERY_STEP, W.registry(), context, set())
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        self.assertEqual(window.current_episode, episode.id)


class TestMakingAndUnmakingBookmarks(WindowTestCase):
    """Creating one from the keyboard, and taking it back off.

    A bookmark that can be made and never removed is a bookmark people stop
    making, so both halves are part of the feature rather than one of them
    being a later nicety.
    """

    def test_every_keystroke_the_prompt_shows_is_one_the_window_answers(self):
        """Settings was listed with `Ctrl+,` beside it, and on the cog's
        tooltip, and nothing was listening for it."""
        import podlibre.__main__ as launcher

        window = self.window()
        registry = launcher.build_registry(window)
        shown = {command.shortcut for command in registry.all()
                 if command.shortcut}
        bound = {s.key().toString() for s in window.findChildren(QShortcut)}
        self.assertIn("Ctrl+,", shown)
        self.assertEqual(shown - bound, set())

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

    def test_the_list_forgets_it_once_the_show_has(self):
        """The list is filled when it is opened, so what it says is what the
        show says now rather than what it said when the window was built."""
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        bookmark = show.add_bookmark(episode.id, "Finish the edit")

        window = self.window()
        window.find_bookmarks = show.bookmarks

        def said():
            window.open_bookmarks()
            window.bookmarks.hide()
            listing = window.bookmarks._list
            return [listing.item(n).text() for n in range(listing.count())]

        self.assertIn("Finish the edit", said())
        show.remove_bookmark(bookmark.id)
        self.assertEqual(said(), [i18n.t("nav.no_bookmarks")])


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
        self.assertIs(window.stack.currentWidget(), window.pages["workflow"])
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
        rows = W.phase_progress(EVERY_STEP, W.registry(), context, set())
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)

        labels = [b.text() for b in window.workflow_page.findChildren(QPushButton)]
        self.assertNotIn(i18n.t("workflow.first_episode"), labels)
        self.assertEqual(window.current_episode, episode.id)


class TestWritingAFieldDoesNotMoveThePage(WindowTestCase):
    """Editing a field in the metadata form threw you onto another page.

    A step's state is read from the data, so writing a field means drawing
    the workflow again -- and the redraw opened the episode, which lands on
    its first step. Typing a subtitle and pressing Tab took you to Import
    audio.
    """

    def show_and_window(self):
        from podlibre.__main__ import attach_show
        show = Show.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        window = self.window()
        attach_show(window, show)
        return show, episode, window

    def a_plugin_serving_the_first_step(self, window):
        """So there is somewhere else to be thrown to, which is the bug: with
        nothing but the shell, the first step with a page is the metadata
        form itself and the jump is invisible."""
        window.mount_page("recorder", QLabel("Recorder"))
        window.remember_activities(
            {"import_audio": "recorder"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("recorder",), title="Import audio")])

    def test_an_episode_field_leaves_you_where_you_were(self):
        from podlibre.__main__ import open_episode, save_detail
        show, episode, window = self.show_and_window()
        self.a_plugin_serving_the_first_step(window)
        open_episode(window, show, episode.id)
        self.assertEqual(window.current_page(), "recorder",
                         "opening an episode lands on the work")
        window.open_activity("metadata")
        self.assertEqual(window.current_page(), "episode_details")

        save_detail(window, show, F.EPISODE, episode.id, "subtitle", "Quiet")
        self.assertEqual(window.current_page(), "episode_details")
        self.assertEqual(show.field(F.EPISODE, episode.id, "subtitle"),
                         "Quiet")

    def test_and_the_workflow_is_still_redrawn(self):
        """It has to be: the step that was just satisfied would go on saying
        it was waiting."""
        from podlibre.__main__ import open_episode, save_detail
        show, episode, window = self.show_and_window()
        open_episode(window, show, episode.id)
        drawn = []
        window.workflow_page.show_workflow = (
            lambda *args, **kw: drawn.append(args))
        save_detail(window, show, F.EPISODE, episode.id, "subtitle", "Quiet")
        self.assertTrue(drawn, "the workflow was not drawn again")


class TestPublishingWaitsForWhatAFeedNeeds(WindowTestCase):
    """A directory refuses a feed without certain fields, so the step that
    would publish one is refused first -- with a list of what to fill in.

    Publishing a feed that will be rejected is worse than not publishing:
    the files go up, the submission fails days later, and nothing on screen
    ever said which field was empty.
    """

    def show_and_window(self):
        from podlibre.__main__ import attach_show
        show = Show.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.addCleanup(show.close)
        window = self.window()
        attach_show(window, show)
        return show, window

    def filled_in(self, show):
        """Everything a feed is refused without."""
        show.set_fields(F.SHOW, 1, {
            "description": "Short waves.", "language": "fr",
            "image": "cover.jpg"})
        show.set_field(F.SHOW, 1, "category", ["Arts > Books"])

    def test_the_step_is_refused_while_a_field_is_empty(self):
        _show, window = self.show_and_window()
        self.assertFalse(window.may_start("publish_show"))
        self.assertEqual(window.panel.current(), "errors",
                         "the drawer did not open on what is missing")
        self.assertTrue(window.errors_page.waiting())

    def test_and_allowed_once_they_are_filled_in(self):
        show, window = self.show_and_window()
        self.filled_in(show)
        self.assertTrue(window.may_start("publish_show"))
        self.assertEqual(window.panel.current(), "")
        self.assertFalse(window.errors_page.waiting())

    def test_only_the_steps_that_publish_are_refused(self):
        """A workflow that would not let you edit audio until the feed was
        valid has the dependency backwards."""
        _show, window = self.show_and_window()
        for step in ("import_audio", "metadata", "edit_audio", "chapters"):
            self.assertTrue(window.may_start(step), step)

    def test_what_is_missing_is_named_where_it_lives(self):
        from podlibre.__main__ import missing_before_publishing
        show, _window = self.show_and_window()
        entries = missing_before_publishing(show)
        self.assertEqual([token for token, _label in entries],
                         [(F.SHOW, 1, key) for key in
                          ("description", "language", "image", "category")])
        self.assertTrue(all(label.startswith("Ondes")
                            for _token, label in entries), entries)

    def test_an_episode_with_audio_is_asked_about_too(self):
        from podlibre.__main__ import missing_before_publishing
        show, _window = self.show_and_window()
        self.filled_in(show)
        episode = show.add_episode("Pilot")
        self.assertEqual(missing_before_publishing(show), [],
                         "an episode with nothing recorded is not published")

        show.add_clip(episode.id, os.path.join(episode.directory, "a.wav"),
                      1000)
        show.set_field(F.EPISODE, episode.id, "title", "")
        self.assertEqual([token for token, _label in
                          missing_before_publishing(show)],
                         [(F.EPISODE, episode.id, "title")])

    def test_an_unticked_box_is_an_answer_and_not_a_gap(self):
        """`itunes:explicit` is required and written either way, so asking
        the user to fill it in would be asking them to agree with it."""
        show, _window = self.show_and_window()
        self.assertNotIn("explicit",
                         [d.key for d in show.missing_required(F.SHOW)])

    def test_opening_another_podcast_takes_the_list_away(self):
        """It belongs to the podcast it was raised for: another podcast's
        empty fields are not this one's business."""
        from podlibre.__main__ import attach_show
        _show, window = self.show_and_window()
        window.may_start("publish_show")
        self.assertTrue(window.errors_page.waiting())

        second = Show.create(os.path.join(self.tmp, "Second"), "Second")
        self.addCleanup(second.close)
        attach_show(window, second)
        self.assertFalse(window.errors_page.waiting())

    def test_a_row_goes_to_the_field_and_puts_the_cursor_in_it(self):
        show, window = self.show_and_window()
        window.may_start("publish_show")
        row = window.errors_page.findChildren(QPushButton)[0]
        row.click()
        self.assertEqual(window.current_page(), "show_details")
        self.assertIs(window.focusWidget(),
                      window.show_details_page._controls["description"])

    def test_a_field_filled_in_leaves_the_list(self):
        from podlibre.__main__ import save_detail
        show, window = self.show_and_window()
        window.may_start("publish_show")
        before = len(window.errors_page.findChildren(QPushButton))
        save_detail(window, show, F.SHOW, 1, "language", "fr")
        self.assertEqual(len(window.errors_page.findChildren(QPushButton)),
                         before - 1)

    def test_and_the_last_one_closes_it_and_goes_back_to_publishing(self):
        from podlibre.__main__ import save_detail
        show, window = self.show_and_window()
        window.mount_page("local_publish", QLabel("Publish"))
        window.remember_activities(
            {"publish_show": "local_publish"},
            [W.Activity("publish_show", W.SCOPE_SHOW, "publish",
                        provides=("local_publish",), title="Publish locally")])
        window.may_start("publish_show")
        self.assertEqual(window.panel.current(), "errors")

        for key, value in (("description", "Short waves."),
                           ("language", "fr"), ("image", "cover.jpg"),
                           ("category", ["Arts > Books"])):
            save_detail(window, show, F.SHOW, 1, key, value)

        self.assertFalse(window.errors_page.waiting())
        self.assertEqual(window.panel.current(), "",
                         "the drawer stayed open with nothing to say")
        self.assertEqual(window.current_page(), "local_publish")
        self.assertEqual(window.status.text(), i18n.t("missing.ready"))


class TestTheLogIsInTheDrawer(WindowTestCase):
    """Somebody reporting a problem is asked for the log, and there was none.

    The status line says one thing at a time and forgets it, the Errors
    panel holds what is wrong now rather than what happened, and a windowed
    build has no terminal behind it to go and read.
    """

    def panel(self, log=None):
        from podlibre.ui.screens import LogPanel

        panel = LogPanel(log if log is not None else L.Log())
        self.addCleanup(panel.deleteLater)
        return panel

    def test_it_shows_what_has_been_said(self):
        log = L.Log()
        log.say("Opened Ondes Courtes")
        log.say("The server answered 404.", level=L.ERROR, source="rss_import")
        shown = self.panel(log).view.toPlainText()
        self.assertIn("Opened Ondes Courtes", shown)
        self.assertIn("rss_import", shown)
        self.assertIn("ERROR", shown)

    def test_with_nothing_said_it_says_so(self):
        self.assertEqual(self.panel().view.toPlainText(),
                         i18n.t("log.nothing"))

    def test_it_catches_up_with_what_was_said_while_it_was_drawn(self):
        """A line can be said from a worker thread, which may not touch a
        widget -- so the panel draws rather than being pushed to."""
        log = L.Log()
        panel = self.panel(log)
        log.say("Importing audio")
        panel.refresh()
        self.assertIn("Importing audio", panel.view.toPlainText())

    def test_and_does_not_redraw_when_nothing_has_been_said(self):
        """It catches up once a second while it is open; a log nobody has
        written to does not need drawing again."""
        log = L.Log()
        panel = self.panel(log)
        log.say("one")
        panel.refresh()
        panel.view.setPlainText("left alone")
        panel.refresh()
        self.assertEqual(panel.view.toPlainText(), "left alone")

    def test_copying_it_hands_over_the_build_as_well(self):
        """Which build, which Qt and which machine is half of what a
        maintainer asks for next."""
        from podlibre import __version__

        log = L.Log()
        log.say("Importing audio")
        panel = self.panel(log)
        panel.copy.click()
        QApplication.processEvents()
        copied = QApplication.clipboard().text()
        self.assertIn(__version__, copied)
        self.assertIn("Qt ", copied)
        self.assertIn("Importing audio", copied)

    def test_and_says_that_it_did(self):
        window = self.window()
        window.log_page.copy.click()
        QApplication.processEvents()
        self.assertEqual(window.status.text(), i18n.t("panel.copied"))

    def test_the_drawer_has_a_tab_for_it(self):
        window = self.window()
        self.assertIn("log", window.panel.tabs())

    def test_the_window_logs_what_it_says(self):
        """The line the user saw two minutes ago is usually the one they are
        trying to report.

        Into a log of its own: the window writes to the one the whole
        process shares, and a test asserting about that is asserting about
        whatever five hundred other tests have said into it.
        """
        mine = L.Log()
        was, L.LOG = L.LOG, mine
        self.addCleanup(setattr, L, "LOG", was)
        self.window().set_status("Published 3 episodes")
        self.assertEqual(mine.lines()[-1].said, "Published 3 episodes")


class TestHandingOverWhatIsWrong(WindowTestCase):
    """A list you can read and cannot hand over is a list that gets retyped
    by hand and arrives wrong."""

    def filled(self):
        window = self.window()
        window.errors_page.set_missing([("description", "Description")])
        window.errors_page.set_failures([("mood/main.py", "boom")])
        task = self.tasks.start("Fetching the feed", owner="rss_import")
        self.tasks.finish(task.id, error="The server answered 404.")
        window.errors_page.refresh()
        return window

    def test_all_three_kinds_are_in_the_text(self):
        said = self.filled().errors_page.text()
        self.assertIn("Description", said)
        self.assertIn("mood/main.py: boom", said)
        self.assertIn("Fetching the feed: The server answered 404.", said)

    def test_it_is_built_from_the_data_rather_than_the_labels(self):
        """A panel that copied its own widgets would copy whatever was on
        screen when the language last changed."""
        window = self.filled()
        i18n.set_language(LOCALES, "fr")
        self.addCleanup(i18n.set_language, LOCALES, "en")
        self.assertIn(i18n.t("errors.plugins"), window.errors_page.text())

    def test_with_nothing_wrong_it_says_so(self):
        window = self.window()
        self.assertEqual(window.errors_page.text(), i18n.t("errors.nothing"))

    def test_copying_puts_it_on_the_clipboard_under_the_build(self):
        from podlibre import __version__

        window = self.filled()
        window.errors_page.copy.click()
        QApplication.processEvents()
        copied = QApplication.clipboard().text()
        self.assertTrue(copied.startswith(f"Podlibre {__version__}"), copied)
        self.assertIn("mood/main.py: boom", copied)
        self.assertEqual(window.status.text(), i18n.t("panel.copied"))


class TestTheErrorsTabHoldsMoreThanPublishing(WindowTestCase):
    """Three kinds of trouble, under one question -- why can I not get on?

    The panel was headed "Before you publish", which is a lie over a plugin
    that would not load, and only the fields have anything to do with
    publishing.
    """

    def said(self, window):
        return [label.text()
                for label in window.errors_page.findChildren(QLabel)]

    def test_it_is_headed_by_what_it_holds(self):
        window = self.window()
        self.assertEqual(window.errors_page._headings[0].text(),
                         i18n.t("errors.title"))

    def test_a_plugin_that_would_not_load_is_under_its_own_heading(self):
        window = self.window()
        window.errors_page.set_failures([("mood/main.py", "boom")])
        said = self.said(window)
        self.assertIn(i18n.t("errors.plugins"), said)
        self.assertTrue(any("boom" in one for one in said), said)
        self.assertNotIn(i18n.t("missing.title"), said,
                         "a plugin that would not load is not about publishing")

    def test_work_that_failed_is_under_its_own_heading(self):
        window = self.window()
        task = self.tasks.start("Exporting")
        self.tasks.finish(task.id, error="No such file")
        said = self.said(window)
        self.assertIn(i18n.t("errors.tasks"), said)
        self.assertTrue(any("No such file" in one for one in said), said)
        self.assertNotIn(i18n.t("missing.title"), said)

    def test_the_fields_keep_the_heading_that_is_about_publishing(self):
        window = self.window()
        window.errors_page.set_missing(
            [((F.SHOW, 1, "language"), "Ondes · Language")])
        said = self.said(window)
        self.assertIn(i18n.t("missing.title"), said)
        self.assertNotIn(i18n.t("errors.plugins"), said)

    def test_with_nothing_wrong_it_says_so(self):
        window = self.window()
        self.assertIn(i18n.t("errors.nothing"), self.said(window))

    def test_the_tab_says_how_many_things_are_wrong(self):
        """Nothing but a refused publish ever opens this tab, so a failed
        task and a plugin that would not load sat in it unseen."""
        window = self.window()
        tab = window.panel._tabs["errors"]
        self.assertEqual(tab.text(), i18n.t("nav.errors"))
        window.errors_page.set_failures([("a.py", "boom"), ("b.py", "bang")])
        self.assertEqual(tab.text(), f"{i18n.t('nav.errors')} (2)")
        window.errors_page.set_failures([])
        self.assertEqual(tab.text(), i18n.t("nav.errors"))

    def test_a_failed_task_is_counted_there_too(self):
        window = self.window()
        task = self.tasks.start("Exporting")
        self.tasks.finish(task.id, error="No such file")
        self.assertEqual(window.panel._tabs["errors"].text(),
                         f"{i18n.t('nav.errors')} (1)")

    def test_and_the_count_survives_the_language(self):
        window = self.window()
        window.errors_page.set_failures([("a.py", "boom")])
        i18n.set_language(LOCALES, "fr")
        window.retranslate()
        self.assertEqual(window.panel._tabs["errors"].text(), "Erreurs (1)")


class TestABookmarkIsNamedAfterThePlace(WindowTestCase):
    """"Pilot" in a list of bookmarks says neither which podcast it belongs
    to nor what you were doing when you marked it. The dialog offers the
    place: the podcast, the episode by number, and the step.
    """

    def show_and_window(self):
        from podlibre.__main__ import attach_show
        show = Show.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.addCleanup(show.close)
        window = self.window()
        attach_show(window, show)
        return show, window

    def offered(self, show, window) -> str:
        """What the dialog starts with, with nobody there to answer it."""
        from podlibre.__main__ import add_bookmark
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText",
                        return_value=("", False)) as asked:
            add_bookmark(window, show)
        self.assertTrue(asked.called, "it never asked")
        return asked.call_args.kwargs["text"]

    def test_the_podcast_the_episode_and_the_step(self):
        from podlibre.__main__ import new_episode
        show, window = self.show_and_window()
        new_episode(window, show)
        self.assertEqual(
            self.offered(show, window),
            f"Ondes / {i18n.t('activity.episodes.title')} / Episode 1"
            f" / {i18n.t('activity.metadata.title')}")

    def test_the_declared_number_beats_the_order_in_the_folder(self):
        """It is what the feed says and what the listener hears."""
        from podlibre.__main__ import new_episode
        show, window = self.show_and_window()
        new_episode(window, show)
        episode, = show.episodes()
        show.set_field(F.EPISODE, episode.id, "episode_number", 12)
        self.assertIn(i18n.t("episode.numbered", number=12),
                      self.offered(show, window))

    def test_with_no_episode_open_it_says_so_rather_than_asking(self):
        show, window = self.show_and_window()
        from podlibre.__main__ import add_bookmark
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText") as asked:
            add_bookmark(window, show)
        self.assertFalse(asked.called)
        self.assertEqual(window.status.text(), i18n.t("bookmark.needs_episode"))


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

    def test_making_an_episode_does_not_ask_for_a_title(self):
        """The title is the last thing a podcaster decides, usually after
        there is a recording to name. A dialog demanding one first stands
        between the user and the work with nothing to offer."""
        from unittest import mock

        from podlibre.__main__ import new_episode
        show, window = self.show_and_window()
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText") as asked:
            new_episode(window, show)
        self.assertFalse(asked.called, "it stopped to ask for a title")
        episode, = show.episodes()
        self.assertEqual(episode.title, "Episode 1")
        self.assertEqual(window.current_episode, episode.id)

    def test_and_numbers_each_one_after_the_last(self):
        """`Untitled episode` three times over is a list nobody can read."""
        from podlibre.__main__ import new_episode
        show, window = self.show_and_window()
        new_episode(window, show)
        new_episode(window, show)
        self.assertEqual([e.title for e in show.episodes()],
                         ["Episode 1", "Episode 2"])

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
        # No episode is open any more, and what is on screen is the podcast's
        # own work -- its first step -- rather than an episode that is gone.
        self.assertIsNone(window.current_episode)
        self.assertEqual(window.current_page(), "show_details")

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
        return self.sidebar_entry(window, label)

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
        window.show_page("shows")
        self.assertEqual(window.header.trail(),
                         [i18n.t("nav.shows")])

    def test_no_page_says_podlibre(self):
        window = self.window()
        for key in window.pages:
            window.show_page(key)
            self.assertNotIn("Podlibre", window.header.trail(), key)

    def test_the_home_page_says_nothing(self):
        """It carries its own heading, and the title bar is right above it."""
        window = self.window()
        window.show_page("home")
        self.assertEqual(window.header.trail(), [])

    def test_the_workflow_page_says_the_show_and_the_episode(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(EVERY_STEP, W.registry(), context, set())

        window = self.window()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        # The whole way down, as a trail: a centred title could say only the
        # last part, so the window named a step with no way to tell which
        # episode of which podcast it belonged to.
        self.assertEqual(window.header.trail()[:3],
                         ["Show", i18n.t("activity.episodes.title"), "Pilot"])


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


class TestTheStatusBarSaysItWithoutBeingAsked(WindowTestCase):
    """Nothing watched the task registry, so nothing ever asked it to.

    `refresh_status` was written and left with no caller when the plugin host
    was replaced, and the result was a window that said "Nothing running"
    throughout a step that took half a minute: a user who clicked Publish saw
    no evidence anything had happened until the folder appeared.
    """

    def test_a_task_starting_is_named(self):
        window = self.window()
        self.tasks.start("Exporting the episodes", total=3, owner="publish")
        self.assertEqual(window.status.text(), "Exporting the episodes")

    def test_progress_arrives_as_it_is_made(self):
        window = self.window()
        task = self.tasks.start("Publishing", total=3, owner="publish")
        self.tasks.progress(task.id, 1, note="episode-one.mp3")
        self.assertEqual(window.status.text(), "episode-one.mp3")

    def test_the_last_word_about_the_work_is_left_standing(self):
        """What the work said about itself beats "Nothing running"."""
        window = self.window()
        task = self.tasks.start("Publishing", total=1, owner="publish")
        self.tasks.progress(task.id, 1, note="feed.xml")
        window.set_status("Published 1 episode(s) to /tmp/somewhere")
        self.tasks.finish(task.id)
        self.assertEqual(window.status.text(),
                         "Published 1 episode(s) to /tmp/somewhere")

    def test_an_error_is_left_standing_too(self):
        window = self.window()
        task = self.tasks.start("Publishing", total=1, owner="publish")
        window.set_status("ValueError: that is not audio")
        self.tasks.finish(task.id, error="ValueError: that is not audio")
        self.assertEqual(window.status.text(), "ValueError: that is not audio")

    def test_one_of_two_finishing_leaves_the_other_named(self):
        window = self.window()
        first = self.tasks.start("Exporting the episodes", total=1, owner="p")
        self.tasks.start("Transcribing", total=1, owner="q")
        self.tasks.finish(first.id)
        self.assertEqual(window.status.text(), "Transcribing")

    def test_the_tasks_screen_is_told(self):
        """It knows how to catch up in one redraw; it was never told to."""
        window = self.window()
        told = []
        window.tasks_page.something_changed = lambda: told.append(True)
        self.tasks.start("Publishing", total=1, owner="publish")
        self.assertTrue(told)

    def test_a_worker_thread_can_say_something(self):
        """`Plugin.say` says it is safe from a worker thread, so it must be.

        The words travel as a signal, which is what puts the writing on the
        thread that draws -- a label written from the thread doing the work
        is a crash waiting for a slow machine.
        """
        window = self.window()
        thread = threading.Thread(target=window.set_status, args=("From afar",))
        thread.start()
        thread.join()
        QApplication.processEvents()
        self.assertEqual(window.status.text(), "From afar")


class TestHowFarAlongTheWorkIs(WindowTestCase):
    """A bar and a number along the bottom, for work that takes a while.

    "Publishing" with nothing moving for half a minute is indistinguishable
    from a button that did nothing.
    """

    def test_a_running_task_shows_its_percentage(self):
        window = self.window()
        task = self.tasks.start("Exporting", total=200, owner="x")
        self.tasks.progress(task.id, 84)
        self.assertTrue(window.status_bar.isVisibleTo(window))
        self.assertEqual(window.status_bar.value(), 42)
        self.assertEqual(window.status_percent.text(),
                         i18n.t("tasks.percent", percent=42))

    def test_a_task_nobody_measured_sweeps_instead_of_lying(self):
        """Nothing rather than nought: a bar reading 0% through work that is
        halfway done is the lie this was written to stop."""
        window = self.window()
        self.tasks.start("Uploading", owner="x")
        self.assertEqual((window.status_bar.minimum(),
                          window.status_bar.maximum()), (0, 0))
        self.assertFalse(window.status_percent.isVisibleTo(window))

    def test_two_tasks_are_averaged(self):
        window = self.window()
        first = self.tasks.start("One", total=10, owner="x")
        second = self.tasks.start("Two", total=10, owner="y")
        self.tasks.progress(first.id, 8)
        self.tasks.progress(second.id, 2)
        self.assertEqual(window.status_bar.value(), 50)

    def test_one_task_without_a_total_takes_the_number_away(self):
        """The mean of the two that can be counted is not how far three
        tasks have got."""
        window = self.window()
        measured = self.tasks.start("One", total=10, owner="x")
        self.tasks.start("Two", owner="y")
        self.tasks.progress(measured.id, 8)
        self.assertFalse(window.status_percent.isVisibleTo(window))

    def test_the_bar_goes_when_the_work_is_over(self):
        """A bar left at 100% beside a sentence about work that finished a
        minute ago reads as work still going on."""
        window = self.window()
        task = self.tasks.start("Exporting", total=10, owner="x")
        self.tasks.progress(task.id, 10)
        self.tasks.finish(task.id)
        self.assertFalse(window.status_bar.isVisibleTo(window))
        self.assertFalse(window.status_percent.isVisibleTo(window))

    def test_a_percentage_is_a_whole_number_or_nothing(self):
        task = self.tasks.start("One", total=3, owner="x")
        self.tasks.progress(task.id, 1)
        self.assertEqual(task.percent, 33)
        self.assertIsNone(self.tasks.start("Two", owner="x").percent)

    def test_a_new_total_starts_the_counting_again(self):
        """Publishing is one task counted two ways -- milliseconds of audio,
        then files -- and the second inherited the first's finished count, so
        the bar sat at 100% through the whole of it."""
        task = self.tasks.start("Exporting", total=15000, owner="x")
        self.tasks.progress(task.id, 15000)
        self.tasks.rename(task.id, "Publishing", 2)
        self.assertEqual(task.done, 0)
        self.assertEqual(task.percent, 0)


class TestTheDrawerAtTheFoot(WindowTestCase):
    """What is running, what is wrong and what has been said, under the work.

    They were screens of their own: looking at what was running took the
    work off the screen to show you a list, and coming back was a navigation
    step. They are things to glance at while you are somewhere else.
    """

    def order(self, window) -> list:
        return widgets_in(window.panel._column)

    def test_the_ribbon_rides_on_top_of_the_drawer_when_it_is_open(self):
        """A tab belongs above what it opens. Open, the row of tabs sat
        under the panel it had opened, so the eye went down past a page of
        tasks to find the word Tasks below it."""
        window = self.window()
        panel = window.panel
        self.assertEqual(self.order(window), [panel.stack, panel.handle])
        window.open_panel("tasks")
        self.assertEqual(self.order(window), [panel.handle, panel.stack])

    def test_and_goes_back_to_the_foot_when_it_shuts(self):
        window = self.window()
        panel = window.panel
        window.open_panel("tasks")
        window.close_panel()
        self.assertEqual(self.order(window), [panel.stack, panel.handle])

    def test_it_really_is_drawn_above_it(self):
        """The layout is the claim; this is the claim kept."""
        window = self.window()
        window.resize(900, 600)
        window.show()
        self.addCleanup(window.hide)
        window.open_panel("tasks")
        QApplication.processEvents()
        panel = window.panel
        self.assertLessEqual(panel.handle.y() + panel.handle.height(),
                             panel.stack.y())

    def test_the_line_it_carries_moves_with_it(self):
        """Above when the strip is the foot of the window, below when it is
        the lid of the drawer."""
        window = self.window()
        self.assertFalse(window.panel.handle.property("above"))
        window.open_panel("tasks")
        self.assertTrue(window.panel.handle.property("above"))
        window.close_panel()
        self.assertFalse(window.panel.handle.property("above"))

    def test_it_starts_shut(self):
        window = self.window()
        self.assertEqual(window.panel.current(), "")
        self.assertFalse(window.panel.stack.isVisibleTo(window.panel))

    def test_a_tab_opens_it(self):
        window = self.window()
        window.open_panel("tasks")
        self.assertEqual(window.panel.current(), "tasks")
        self.assertIs(window.panel.stack.currentWidget(), window.tasks_page)

    def test_the_cross_shuts_it(self):
        """A tab is what opens the drawer; the cross is what shuts it,
        which is how every panel on every desktop is shut."""
        window = self.window()
        window.open_panel("errors")
        window.panel._close.click()
        self.assertEqual(window.panel.current(), "")

    def test_and_there_is_no_cross_until_there_is_something_to_shut(self):
        """Shut, the strip is a row of tabs and a status line. A cross on
        it would be a button for closing what is not open."""
        window = self.window()
        self.assertFalse(window.panel._close.isVisibleTo(window.panel))
        window.open_panel("errors")
        self.assertTrue(window.panel._close.isVisibleTo(window.panel))
        window.panel.close_panel()
        self.assertFalse(window.panel._close.isVisibleTo(window.panel))

    def test_the_cross_stays_at_the_end_of_the_row(self):
        """Tabs arrive as plugins do, and each of them would otherwise land
        to the right of it -- which is how the grip for resizing the window
        came to sit in the middle of the strip. The grip itself is not in
        the row any more: it is pinned to the corner, which is the one place
        a late tab cannot push it out of."""
        window = self.window()
        window.open_panel("errors")
        window.panel.add_tab("late", "Late", QWidget())
        row = [one for one in widgets_in(window.panel.handle.layout())
               if one is not None]
        self.assertEqual(row[-1], window.panel._close)

    def test_the_grip_is_only_there_when_the_strip_is_the_foot(self):
        """Open, the strip is the drawer's lid, and a corner to pull that
        is not in the corner is a corner to pull by mistake."""
        window = self.window()
        self.assertTrue(window.panel._grip.isVisibleTo(window.panel))
        window.open_panel("errors")
        self.assertFalse(window.panel._grip.isVisibleTo(window.panel))
        window.panel.close_panel()
        self.assertTrue(window.panel._grip.isVisibleTo(window.panel))

    def test_the_same_tab_again_shuts_it(self):
        """One button going both ways, like every other drawer handle."""
        window = self.window()
        window.open_panel("errors")
        window.panel._tabs["errors"].click()
        self.assertEqual(window.panel.current(), "")

    def test_opening_it_is_not_leaving_the_page(self):
        """Which is the point: the work stays where it was."""
        window = self.window()
        window.show_page("shows")
        been = list(window._history)
        window.open_panel("tasks")
        self.assertEqual(window.current_page(), "shows")
        self.assertEqual(window._history, been,
                         "the drawer was remembered as somewhere you had been")

    def test_the_sidebar_does_not_repeat_what_the_handle_holds(self):
        """An entry pinned at the foot of the sidebar for a tab that is on
        screen whatever you are doing is the same button twice, two corners
        apart."""
        window = self.window()
        labels = [b.text() for b in window.sidebar.findChildren(QPushButton)]
        for key in ("tasks", "errors", "log"):
            self.assertNotIn(i18n.t(f"nav.{key}"), labels, key)

    def test_a_tab_on_the_handle_opens_it(self):
        """Which is how the drawer is reached, besides the palette."""
        window = self.window()
        tabs = [b for b in window.panel.handle.findChildren(QPushButton)
                if b.text() == i18n.t("nav.log")]
        self.assertEqual(len(tabs), 1)
        tabs[0].click()
        self.assertEqual(window.panel.current(), "log")


class TestProgressHasOneHome(WindowTestCase):
    """The same number was drawn in three places: under the plugin's page,
    along the foot of the window, and on the Tasks screen."""

    def test_the_handle_carries_it_while_the_drawer_is_shut(self):
        window = self.window()
        task = self.tasks.start("Exporting", total=4, owner="x")
        self.tasks.progress(task.id, 1)
        self.assertTrue(window.status_bar.isVisibleTo(window.panel))
        self.assertEqual(window.status_percent.text(),
                         i18n.t("tasks.percent", percent=25))

    def test_and_gives_it_up_when_the_tasks_themselves_are_on_show(self):
        """Each of them carries its own bar there, with a Stop beside it."""
        window = self.window()
        task = self.tasks.start("Exporting", total=4, owner="x")
        self.tasks.progress(task.id, 1)
        window.open_panel("tasks")
        self.assertFalse(window.status_bar.isVisibleTo(window.panel))
        window.close_panel()
        self.assertTrue(window.status_bar.isVisibleTo(window.panel))

    def test_a_plugins_page_is_only_its_own_page(self):
        """The strip of tasks under it is gone: it was the same work drawn a
        second time, a redraw away from the one in the drawer."""
        window = self.window()
        page = QLabel("Tagger")
        window.mount_page("tagger", page)
        self.assertIs(window.pages["tagger"], page)


class TestWhatGoesInACheckedLayout(WindowTestCase):
    """Rows that are rebuilt are widgets, never bare layouts.

    A sub-layout added to another layout belongs to Python until something
    takes it over, and a screen that clears its layout takes it back out --
    so Python frees it and Qt frees it. Nothing raises: the heap is corrupted
    and the application dies in the event loop some seconds later, with
    nothing in the stack to say which redraw was to blame. It took a card
    redrawn several times a second -- a task reporting progress -- to show up
    at all, and the same shape was waiting in two older screens.
    """

    def rebuilt(self):
        """Everything that builds a row inside a layout that gets cleared."""
        from podlibre.ui.fields_editor import FieldsEditor
        from podlibre.ui.screens import PluginsScreen, task_card

        form = FieldsEditor("show_details.title", "show_details.subtitle")
        plugins = PluginsScreen()
        task = self.tasks.start("Exporting", total=4, owner="x")
        return {
            "a task card": task_card(task),
            "a field row": form._row(
                F.FieldDef(key="title", target=F.SHOW), "A show"),
            "a card's title row": plugins._title_row("Local audio", QLabel()),
        }

    def bare_layouts(self, widget) -> list:
        """Any layout put straight into another layout, however deep.

        A layout inside a *widget* is fine: the widget owns it, and the
        widget is what the row is taken out as.
        """
        found, walking = [], [widget.layout()] if widget.layout() else []
        while walking:
            layout = walking.pop()
            for at in range(layout.count()):
                item = layout.itemAt(at)
                if item.layout() is not None:
                    found.append(item.layout())
                    walking.append(item.layout())
                elif item.widget() is not None and item.widget().layout():
                    walking.append(item.widget().layout())
        return found

    def test_each_one_is_a_widget(self):
        for what, built in self.rebuilt().items():
            self.assertIsInstance(built, QWidget, what)

    def test_and_holds_no_layout_inside_a_layout(self):
        for what, built in self.rebuilt().items():
            self.assertEqual(self.bare_layouts(built), [], what)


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

    def test_opening_a_show_opens_the_first_step_of_its_workflow(self):
        """Describing it. Landing on the list of its steps instead answers a
        question nobody opening a podcast is asking."""
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second")
        open_the_show(window, show)
        self.assertEqual(window.current_page(), "show_details")

    def test_the_podcasts_own_page_is_the_episodes_step(self):
        """So the step called Episodes and the podcast's name in the field
        mean the same place: this page, with its episodes on it."""
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second")
        open_the_show(window, show)
        window.open_activity(window.THE_EPISODES)
        self.assertEqual(window.current_page(), "show")
        self.assertEqual(self.rows(window), ["First", "Second"])

    def test_it_does_not_land_inside_an_episode(self):
        """The bug this screen exists to fix."""
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First", "Second")
        open_the_show(window, show)
        self.assertIsNot(window.stack.currentWidget(), window.pages["workflow"])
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
        page = window.show_page_view
        # `isVisibleTo`, not `isVisible`: the page is not the one on screen
        # -- opening a podcast goes on to its first step -- and everything on
        # a hidden page is invisible, which would make the question vacuous.
        self.assertFalse(page._episodes.isVisibleTo(page))
        self.assertTrue(page._empty.isVisibleTo(page))
        self.assertFalse(page._open.isEnabled())

    def test_the_header_names_the_show(self):
        from podlibre.__main__ import open_the_show
        show, window = self.a_show("First")
        open_the_show(window, show)
        self.assertEqual(window.header.trail()[0], "Ondes Courtes")


class TestRemovingThingsFromTheSidebar(WindowTestCase):
    """Each entry carries a remove button that appears under the pointer.

    And a context menu that does the same, because a control which exists only
    under a pointer cannot be reached by someone who does not use one, and this
    application is meant to be driveable from the keyboard.
    """

    def filled(self):
        for name in ("Ondes Courtes", "Micros de poche"):
            self.library.create(os.path.join(self.tmp, name), name)
        window = self.window()
        window.refresh_sidebar()
        return window

    def remove_buttons(self, window):
        return [b for b in window.sidebar.findChildren(QPushButton)
                if b.objectName() == "SidebarRemove"]

    def test_every_show_gets_one(self):
        window = self.filled()
        self.assertEqual(len(self.remove_buttons(window)), 2)

    def test_they_are_hidden_until_the_pointer_arrives(self):
        window = self.filled()
        for button in self.remove_buttons(window):
            self.assertTrue(button.isHidden())

    def test_hovering_a_row_reveals_its_own_button_only(self):
        window = self.filled()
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
        window = self.filled()
        asked = []
        window.show_forgotten.connect(asked.append)
        window.sidebar.remove_requested.emit(
            "show", os.path.join(self.tmp, "Ondes Courtes"))
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_the_placeholder_rows_have_no_remove_button(self):
        """"No show yet" is not a thing you can remove."""
        window = self.window()
        window.refresh_sidebar()
        self.assertEqual(self.remove_buttons(window), [])

    def test_forgetting_a_show_leaves_its_folder_alone(self):
        from podlibre.__main__ import forget_show
        window = self.filled()
        where = os.path.join(self.tmp, "Ondes Courtes")
        forget_show(window, where)
        self.assertEqual([entry.name for entry in self.library.all()],
                         ["Micros de poche"])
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
        window.show_page("shows")
        self.assertTrue(window.header.back_button.isEnabled())

    def test_it_returns_to_where_you_were(self):
        window = self.window()
        window.show_page("shows")
        window.show_page("workflow")
        window.go_back()
        self.assertEqual(window.current_page(), "shows")

    def test_it_walks_back_more_than_one_step(self):
        window = self.window()
        for page in ("shows", "workflow", "home"):
            window.show_page(page)
        window.go_back()
        window.go_back()
        self.assertEqual(window.current_page(), "shows")

    def test_going_back_is_not_itself_a_step(self):
        """Otherwise back and forward become the same button."""
        window = self.window()
        window.show_page("shows")
        window.show_page("workflow")
        window.go_back()
        window.go_back()
        self.assertFalse(window.header.back_button.isEnabled())

    def test_showing_the_same_page_twice_is_not_a_step(self):
        window = self.window()
        window.show_page("shows")
        window.show_page("shows")
        window.go_back()
        self.assertNotEqual(window.current_page(), "tasks")

    def test_a_page_that_has_gone_is_skipped(self):
        """A plugin screen disappears when its plugin is stopped."""
        from PySide6.QtWidgets import QWidget

        window = self.window()
        # A widget of its own: adding one the stack already holds returns the
        # index it already has, and two keys would point at one page.
        window.mount_page("ghost", QWidget())
        window.show_page("shows")
        window.show_page("ghost")
        window.open_panel("tasks")
        del window.pages["ghost"]
        window.go_back()
        self.assertEqual(window.current_page(), "shows")

    def test_bookmark_is_dead_until_an_episode_is_open(self):
        window = self.window()
        self.assertFalse(window.header.bookmark_action.isEnabled())

    def test_it_wakes_up_on_an_episode(self):
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(EVERY_STEP, W.registry(), context, set())

        window = self.window()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        self.assertTrue(window.header.bookmark_action.isEnabled())

    def test_it_sleeps_again_on_the_show(self):
        from podlibre.__main__ import open_the_show
        show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        context = W.Context(show, episode.id)
        rows = W.phase_progress(EVERY_STEP, W.registry(), context, set())

        window = self.window()
        window.show_episode("Pilot", "0 of 13", rows, show_name="Show",
                            episode_id=episode.id)
        open_the_show(window, show)
        self.assertFalse(window.header.bookmark_action.isEnabled())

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
    """"No show yet" is a statement, not something to click."""

    def placeholder(self, window, label):
        return [b for b in window.sidebar.findChildren(QPushButton)
                if b.text() == label][0]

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

    def test_a_long_name_is_elided_rather_than_cut(self):
        """A name too long for the row, in a window with room for the
        sidebar: what is drawn ends in an ellipsis, and the button goes on
        reporting the whole name."""
        from PySide6.QtCore import Qt as _Qt
        from podlibre.ui.window import _SidebarButton

        long_name = "Ondes Courtes de la Nuit Profonde et Tranquille"
        self.library.create(os.path.join(self.tmp, "Long"), long_name)
        window = self.window()
        window.resize(1100, 400)
        window.refresh_sidebar()
        window.show()
        self.addCleanup(window.hide)
        button = [b for b in window.sidebar.findChildren(_SidebarButton)
                  if b.text() == long_name][0]
        room = button.rect().adjusted(button.PAD, 0, -button.PAD, 0).width()
        self.assertGreater(room, 0, "the sidebar was squeezed to nothing")
        shown = button.fontMetrics().elidedText(
            button.text(), _Qt.TextElideMode.ElideRight, room)
        self.assertNotEqual(shown, button.text(), "it fitted after all")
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


class TestThePodcastsCoverInTheSidebar(WindowTestCase):
    """The column that is always on screen drew every podcast with the same
    microphone, while every other listing of them draws their covers.

    A cover is what a podcast is recognised by. Fifteen pixels of it is not
    the artwork, but it is this podcast rather than a podcast.
    """

    def quartered(self) -> str:
        """A picture whose four quarters are four colours, so a test can
        tell the whole of it from a piece of it."""
        from PySide6.QtGui import QColor, QPainter, QPixmap

        path = os.path.join(self.tmp, "quartered.png")
        block = QPixmap(400, 400)
        painter = QPainter(block)
        for x, y, colour in ((0, 0, "#ff0000"), (200, 0, "#00ff00"),
                             (0, 200, "#0000ff"), (200, 200, "#ffff00")):
            painter.fillRect(x, y, 200, 200, QColor(colour))
        painter.end()
        self.assertTrue(block.save(path))
        return path

    def test_a_cover_is_the_whole_picture_on_a_sharp_screen(self):
        """A painter on a pixmap that has a device pixel ratio works in
        logical pixels and the image was read in device ones: without the
        two being told to agree, every cover in Podlibre was its own
        top-left quarter blown up to fill the square."""
        from podlibre.ui.window import _cover

        for ratio in (1.0, 2.0):
            drawn = _cover(self.quartered(), 96, ratio).toImage()
            edge = drawn.width()
            corners = [drawn.pixelColor(x, y).name() for x, y in
                       ((edge // 4, edge // 4), (3 * edge // 4, edge // 4),
                        (edge // 4, 3 * edge // 4),
                        (3 * edge // 4, 3 * edge // 4))]
            self.assertEqual(corners,
                             ["#ff0000", "#00ff00", "#0000ff", "#ffff00"],
                             f"at {ratio}x")

    def test_and_its_corners_are_cut(self):
        """All four of them: three were square, and at fifteen pixels in
        the sidebar nobody could see which."""
        from podlibre.ui.window import _cover

        drawn = _cover(self.quartered(), 96, 2.0).toImage()
        edge = drawn.width() - 1
        self.assertEqual([drawn.pixelColor(x, y).alpha() for x, y in
                          ((0, 0), (edge, 0), (0, edge), (edge, edge))],
                         [0, 0, 0, 0])

    def an_image(self, colour, width: int = 400, height: int = 400) -> str:
        from PySide6.QtGui import QImage

        path = os.path.join(self.tmp, f"cover-{width}x{height}.png")
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(colour)
        self.assertTrue(image.save(path))
        return path

    def sidebar_with(self, cover: str):
        """A window whose library holds one podcast with that cover.

        Through the constructor, as the launcher does it: the sidebar is
        first drawn from inside `__init__`, so a cover reader attached
        afterwards would show the covers only at the next library change.
        """
        # Once: a second create() on the same folder is an error, and one
        # of these tests wants several covers in a row.
        if not self.library.all():
            self.library.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        window = MainWindow(Registry(), library=self.library,
                            tasks=self.tasks, find_cover=lambda _path: cover)
        self.addCleanup(window.deleteLater)
        window.resize(900, 600)
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        return window, self.sidebar_entry(window, "Ondes Courtes")

    def painted(self, button) -> set:
        """Every colour in the row as it is actually drawn."""
        drawn = button.grab().toImage()
        return {drawn.pixelColor(x, y).name()
                for y in range(drawn.height())
                for x in range(drawn.width())}

    def test_the_row_is_painted_with_the_cover(self):
        _window, button = self.sidebar_with(self.an_image(Qt.GlobalColor.red))
        self.assertIn("#ff0000", self.painted(button))

    def test_a_podcast_with_no_cover_keeps_the_mark(self):
        """Which is the state a new podcast is in, so it is not the odd
        case: the stand-in is drawn and the row is the same shape."""
        _window, button = self.sidebar_with("")
        self.assertIsNone(button._cover)
        self.assertEqual(button.property("mark"), "microphone")
        self.assertNotIn("#ff0000", self.painted(button))

    def test_a_file_that_is_not_an_image_falls_back_to_the_mark(self):
        """A show file can hold a path to anything, including a path to
        nothing: a sidebar that will not draw is worse than a microphone."""
        empty = os.path.join(self.tmp, "not-a-cover.png")
        with open(empty, "w") as handle:
            handle.write("this is not a PNG")
        for path in (empty, os.path.join(self.tmp, "gone.png")):
            with self.subTest(path):
                _window, button = self.sidebar_with(path)
                self.assertIsNone(button._cover)

    def test_it_is_cut_to_a_square_rather_than_squashed(self):
        """A cover is square; a feed somebody else wrote may hold anything."""
        from podlibre.ui import icons
        from podlibre.ui.window import _cover

        drawn = _cover(self.an_image(Qt.GlobalColor.blue, 600, 200),
                       icons.SIZE, 2.0)
        self.assertEqual(drawn.size().width(), drawn.size().height())
        self.assertEqual(drawn.size().width(), icons.SIZE * 2)
        self.assertEqual(drawn.devicePixelRatio(), 2.0)

    def test_the_row_asks_the_launcher_once_per_podcast(self):
        """Reading a show file is the launcher's work, and the sidebar is
        rebuilt on every library change."""
        asked = []
        self.library.create(os.path.join(self.tmp, "One"), "One")
        self.library.create(os.path.join(self.tmp, "Two"), "Two")
        window = MainWindow(Registry(), library=self.library,
                            tasks=self.tasks,
                            find_cover=lambda path: asked.append(path) or "")
        self.addCleanup(window.deleteLater)
        self.assertEqual(sorted(os.path.basename(p) for p in asked),
                         ["One", "Two"])

    def test_a_new_cover_reaches_the_row_without_a_restart(self):
        """Choosing one is the moment the row is wrong, and nothing else
        was going to rebuild the column until the next podcast opened."""
        from podlibre.__main__ import save_detail

        red = self.an_image(Qt.GlobalColor.red)
        window, button = self.sidebar_with("")
        self.assertIsNone(button._cover)
        # The launcher's own reader, so this is the real chain: the field
        # is written, the show file is glanced, the row is drawn.
        window.find_cover = lambda path: Show.glance(path).image
        with Show.open(os.path.join(self.tmp, "Ondes Courtes")) as show:
            save_detail(window, show, F.SHOW, 1, "image", red)
        button = self.sidebar_entry(window, "Ondes Courtes")
        self.assertIsNotNone(button._cover)
        self.assertIn("#ff0000", self.painted(button))

    def test_a_window_with_no_reader_draws_the_marks(self):
        """Every test that builds a window by hand, and the packaging
        check: the sidebar has to draw without one."""
        window = self.window(with_show=True)
        self.assertIsNone(window.find_cover)
        button = self.sidebar_entry(window, "Ondes Courtes")
        self.assertIsNone(button._cover)


class TestStartingAStepByItself(WindowTestCase):
    """The chain the whole state model exists for.

    A plugin imports audio and the user marks it done; a transcription plugin
    that requires a transcript source sees its input appear and starts without
    being asked. It is told over the bus, like everything else a plugin hears:
    the plugin serving the step recognises its own id and the others ignore it.

    Nothing is stored about having started, so a crash loses nothing and
    repeats nothing.
    """

    class Transcriber:
        """Records what it was told instead of transcribing anything."""

        def __init__(self):
            self.told = []

        @hookimpl
        def on_event(self, event_name, event_data):
            if event_name == "start_activity":
                self.told.append(event_data.get("activity"))
            return event_data

    def setUp(self):
        super().setUp()
        self.win = self.window()
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")

        self.transcriber = self.Transcriber()
        if HAVE_PLUGGY:
            from podlibre import loader
            self.win.plugin_manager = loader.manager()
            self.win.plugin_manager.register(self.transcriber)

        self.activity = W.Activity(
            "transcribe", W.SCOPE_EPISODE, "transcribe",
            provides=("whisper",), requires=("transcript",), automatic=True,
            complete=lambda c: c.has_transcript)
        self.win.remember_activities({"transcribe": "whisper"}, [self.activity])
        self.known = W.registry(self.win.plugin_activities())

    def start(self):
        context = W.Context(self.show, self.episode.id,
                            running=self.win.running_plugins)
        steps = W.progress(EVERY_STEP, self.known, context,
                           {"whisper"})
        podlibre.__main__.start_automatic(self.win, self.episode.id, steps)

    @unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
    def test_it_does_not_start_while_its_input_is_missing(self):
        self.start()
        self.assertEqual(self.transcriber.told, [])

    @unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
    def test_it_starts_once_its_input_exists(self):
        self.show.set_field(F.EPISODE, self.episode.id, "transcript",
                            "https://example.invalid/t.vtt")
        self.start()
        self.assertEqual(self.transcriber.told, ["transcribe"])

    @unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
    def test_it_does_not_start_again_once_the_work_is_there(self):
        """Its own output is what stops it: `complete` reads the transcript."""
        self.show.set_field(F.EPISODE, self.episode.id, "transcript",
                            "https://example.invalid/t.vtt")
        with self.show._write() as db:
            db.execute("INSERT INTO segment (episode_id, start_ms, end_ms, text)"
                       " VALUES (?, 0, 1000, 'Bienvenue')", (self.episode.id,))
        self.start()
        self.assertEqual(self.transcriber.told, [])

    def test_a_step_no_plugin_serves_is_skipped_quietly(self):
        self.show.set_field(F.EPISODE, self.episode.id, "transcript", "x")
        self.win.remember_activities({}, [self.activity])
        self.start()                     # nothing serves it: no event, no crash
        self.assertEqual(self.transcriber.told, [])


class TestHowAStateIsShown(WindowTestCase):
    """Six states, each with its own colour and its own mark.

    A mark as well as a colour, because colour alone does not say "done" to
    everyone reading the screen -- and the two are chosen in one table so a
    state cannot gain one and not the other.
    """

    def test_every_state_has_a_look_nothing_else_has(self):
        from podlibre.ui.window import PILL

        self.assertEqual(set(PILL), set(W.STATES))
        for part in ("mark", "ink"):
            seen = [getattr(PILL[state], part) for state in W.STATES]
            self.assertEqual(len(set(seen)), len(seen), part)

    def test_a_chip_wears_the_mark_and_says_the_word(self):
        from podlibre.ui.window import Chip, PILL

        chip = Chip("Prepare", W.STATE_DONE)
        self.addCleanup(chip.deleteLater)
        self.assertEqual(chip.text(), "Prepare")
        self.assertEqual(chip._mark.property("icon_name"),
                         PILL[W.STATE_DONE].mark)
        self.assertFalse(chip._mark.pixmap().isNull())

    def test_and_wears_its_states_colour_through_a_theme_change(self):
        """The mark is a pixmap painted in one colour, so it has to say
        which colour it was asked for or a theme change leaves it there."""
        from podlibre.ui.window import Chip, PILL

        chip = Chip("Prepare", W.STATE_ACTIVE)
        self.addCleanup(chip.deleteLater)
        self.assertEqual(chip._mark.property("icon_token"),
                         PILL[W.STATE_ACTIVE].ink)

    def test_every_states_colour_is_one_a_theme_offers(self):
        """Including the derived ones: `focus` is mixed rather than named,
        and an icon asking for a colour no theme has raises where it paints."""
        from podlibre.ui import theme as theming
        from podlibre.ui.window import PILL

        colours = theming.palette(theming.in_force())
        for state in W.STATES:
            self.assertIn(PILL[state].ink, colours, state)

    def test_the_drawer_holds_the_player(self):
        """Playing is done while you are somewhere else, so it is a tab on
        the drawer rather than a page you go to."""
        window = self.window()
        self.assertIn("player", window.panel._tabs)
        self.assertIs(window.panel._page("player"), window.player)

    def test_and_a_plugin_can_hand_it_an_episode_to_play(self):
        """What `Plugin.listen` reaches: a page with a Play button on it
        does not play the audio itself, it asks for this."""
        from PySide6.QtCore import QUrl

        import tests.test_player as player_tests

        made = player_tests.a_wav(os.path.join(self.tmp, "take.wav"), 0.2)
        window = self.window()
        # Let go of the file before the folder goes, or the decoder says so
        # over every other test's output.
        self.addCleanup(window.player.player.setSource, QUrl())
        self.assertTrue(window.play_episode("Pilot", [(made, 200)]))
        self.assertEqual(window.panel._open, "player")
        self.assertEqual(window.player.title.text(), "Pilot")
        self.assertEqual(window.player.length(), 200)

    def test_a_page_that_draws_the_sound_itself_keeps_the_drawer_shut(self):
        """Three hundred pixels of drawer over a page of meters hides what
        the listening was for."""
        from PySide6.QtCore import QUrl

        import tests.test_player as player_tests

        made = player_tests.a_wav(os.path.join(self.tmp, "take.wav"), 0.2)
        window = self.window()
        self.addCleanup(window.player.player.setSource, QUrl())
        self.assertTrue(window.play_episode("Try", [(made, 200)],
                                            reveal=False))
        self.assertEqual(window.panel._open, "")
        self.assertEqual(window.player.title.text(), "Try")

    def test_and_it_can_carry_on_from_the_same_word(self):
        """One rendering of a passage swapped for another, mid-sentence."""
        from PySide6.QtCore import QUrl

        import tests.test_player as player_tests

        made = player_tests.a_wav(os.path.join(self.tmp, "take.wav"), 0.2)
        window = self.window()
        self.addCleanup(window.player.player.setSource, QUrl())
        with mock.patch.object(window.player, "seek") as seek:
            window.play_episode("Try", [(made, 20_000)], at=7_000,
                                reveal=False)
        seek.assert_called_once_with(7_000)

    def test_from_the_top_is_a_place_too(self):
        """A passage that ran to its end, played again: zero has to mean
        the start, and not "wherever it is"."""
        from PySide6.QtCore import QUrl

        import tests.test_player as player_tests

        made = player_tests.a_wav(os.path.join(self.tmp, "take.wav"), 0.2)
        window = self.window()
        self.addCleanup(window.player.player.setSource, QUrl())
        with mock.patch.object(window.player, "seek") as seek:
            window.play_episode("Try", [(made, 20_000)], at=0)
        seek.assert_called_once_with(0)

    def test_and_with_no_place_asked_for_it_carries_on_where_it_was(self):
        from PySide6.QtCore import QUrl

        import tests.test_player as player_tests

        made = player_tests.a_wav(os.path.join(self.tmp, "take.wav"), 0.2)
        window = self.window()
        self.addCleanup(window.player.player.setSource, QUrl())
        with mock.patch.object(window.player, "seek") as seek:
            window.play_episode("Try", [(made, 20_000)])
        seek.assert_not_called()

    def test_the_window_says_where_its_player_is(self):
        from PySide6.QtCore import QUrl

        import tests.test_player as player_tests

        made = player_tests.a_wav(os.path.join(self.tmp, "take.wav"), 0.2)
        window = self.window()
        self.addCleanup(window.player.player.setSource, QUrl())
        self.assertIsNone(window.playhead())
        window.player.set_episode("Try", [(made, 200)])
        files, position, _playing = window.playhead()
        self.assertEqual(files, (made,))
        self.assertEqual(position, 0)

    def test_and_stops_it_when_asked(self):
        window = self.window()
        with mock.patch.object(window.player, "pause") as pause:
            window.pause_player()
        pause.assert_called_once_with()

    def test_the_player_draws_the_episodes_own_artwork(self):
        """Its own first: an episode that has a picture has it for a reason
        -- a guest, a series, a one-off."""
        self.assertEqual(self.artwork(own="#ff0000", shows="#0000ff"),
                         "#ff0000")

    def test_and_the_podcasts_when_it_has_none(self):
        """Which is the usual case -- most feeds never fill the episode's
        picture -- and an empty square beside a podcast that has a cover is
        the drawer failing to recognise what it is playing."""
        self.assertEqual(self.artwork(own=None, shows="#0000ff"), "#0000ff")

    def test_and_nothing_when_neither_has_one(self):
        self.assertIsNone(self.artwork(own=None, shows=None))

    def artwork(self, own, shows):
        """What the player would draw, as the colour in the middle of it.

        Through the launcher, which is where an episode's picture and a
        podcast's are told apart.
        """
        import podlibre.__main__ as launcher

        show = Show.create(os.path.join(self.tmp, "Artwork"), "Artwork")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        if shows is not None:
            show.set_field(F.SHOW, 1, "image", self.a_picture(shows))
        if own is not None:
            show.set_field(F.EPISODE, episode.id, "image", self.a_picture(own))

        window = self.window()
        window.find_cover = lambda folder: Show.glance(folder).image
        drawn = launcher.artwork(window, show, episode.id)
        if drawn.isNull():
            return None
        middle = drawn.toImage()
        return middle.pixelColor(middle.width() // 2,
                                 middle.height() // 2).name()

    def a_picture(self, colour: str) -> str:
        from PySide6.QtGui import QColor, QPixmap

        path = os.path.join(self.tmp, f"{colour.strip('#')}.png")
        block = QPixmap(64, 64)
        block.fill(QColor(colour))
        self.assertTrue(block.save(path))
        return path

    def test_but_an_episode_with_nothing_in_it_does_not_open_the_drawer(self):
        window = self.window()
        self.assertFalse(window.play_episode("Pilot", []))
        self.assertEqual(window.panel._open, "")

    def test_and_leaving_an_episode_empties_it(self):
        """A player going on playing an episode you have left is the drawer
        saying you are somewhere you are not."""
        window = self.window()
        window.set_open_episode(7, "Le son du silence")
        # No path: what is tested is the length and the name being dropped,
        # and a real file here would have the decoder read it to find that
        # out and complain, over every other test's output.
        window.player.set_episode("Le son du silence", [("", 1_000)])
        window.set_open_episode(None)
        self.assertEqual(window.player.length(), 0)
        self.assertEqual(window.player.title.text(), i18n.t("player.nothing"))

    def test_a_plugins_page_takes_the_themes_ground(self):
        """Every plugin's page is a styled widget, and a styled widget with
        no ground named in the stylesheet paints the desktop's rather than
        the theme's: on the dark theme they came out light."""
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QWidget

        from podlibre import paths as _paths
        from podlibre.ui import theme as theming

        for name, found in theming.discover(_paths.THEMES).items():
            colours = theming.palette(found)
            page = QWidget()
            self.addCleanup(page.deleteLater)
            page.setObjectName("EditorPage")
            page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            page.setStyleSheet(theming.stylesheet(found))
            page.resize(40, 40)
            page.show()
            self.app.processEvents()
            painted = page.grab().toImage().pixelColor(20, 20)
            self.assertEqual(painted, QColor(colours["window"]), name)

    def test_and_the_six_are_six_different_colours_in_each_theme(self):
        """The colour is the whole of what the mark adds, so two states
        drawn in one colour are two states nobody can tell apart."""
        from podlibre import paths as _paths
        from podlibre.ui import theme as theming
        from podlibre.ui.window import PILL

        for name, theme in theming.discover(_paths.THEMES).items():
            colours = theming.palette(theme)
            seen = [colours[PILL[state].ink] for state in W.STATES]
            self.assertEqual(len(set(seen)), len(seen), f"{name}: {seen}")

    def test_the_colour_is_in_the_mark_and_nowhere_else(self):
        """A strip of coloured grounds reads as a row of warnings. What
        varies between steps is the smallest thing on the row."""
        from podlibre.ui.window import Chip

        chip = Chip("Prepare", W.STATE_ONGOING)
        self.addCleanup(chip.deleteLater)
        self.assertEqual(chip.objectName(), "Chip")
        self.assertEqual(chip._word.objectName(), "ChipWord")


class TestWhichStepYouAreOn(WindowTestCase):
    """What makes a step *active*. The workflow is read from the show file,
    which knows what is finished and what is running but not what somebody
    has open in front of them."""

    def test_a_page_a_step_opens_says_which_step(self):
        window = self.window()
        window.show_page("episode_details")
        self.assertEqual(window.current_step, "metadata")

    def test_a_page_no_step_opens_says_nothing(self):
        window = self.window()
        window.show_page("shows")
        self.assertEqual(window.current_step, "")

    def test_and_a_page_serving_two_steps_is_told_which(self):
        """One plugin page serves several steps, so the page alone cannot
        say which of them was opened."""
        window = self.window()
        window.show_page("episode_details", step="chapters")
        self.assertEqual(window.current_step, "chapters")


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

    def test_it_comes_with_the_workflow_and_goes_with_it(self):
        """It used to sit there empty before anything was open, with a tab
        above it that unfolded an empty shelf -- on the page people land on,
        which is the one place that costs most. It costs the page under it a
        jump of the strip's height when a podcast opens, which is a
        navigation that redraws everything anyway.
        """
        # isHidden rather than isVisible: the window itself is never shown in
        # these tests, so isVisible is False for every widget in it and would
        # make each of these pass without testing anything.
        window = self.window()
        self.assertTrue(window.top_bar.isHidden())
        window.top_bar.show_phases(self.rows(window))
        self.assertFalse(window.top_bar.isHidden())

    def test_it_shows_every_step(self):
        """A chip each, the way a bookmark bar holds the places you keep
        going back to. Phases are the headings between them."""
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        texts = self.chips(window)
        self.assertIn("Import audio", texts)
        self.assertNotIn("Prepare", texts)

    def test_and_says_each_steps_name_once_and_once_only(self):
        """A step has a name. The phases were drawn between the runs of
        steps, which gave one step two titles -- "TRANSCRIBE" beside
        "Transcribe" worst of all -- so the strip is the steps and nothing
        else: no phase names, and no rules between them either."""
        window = self.window()
        rows = self.rows(window)
        window.top_bar.show_phases(rows)
        inside = window.top_bar._inner.findChildren(QWidget)
        said = [w.text() for w in inside if isinstance(w, QLabel)]
        for phase, _state, _entries in rows:
            self.assertNotIn(i18n.t(W.phase_title_key(phase)).upper(), said)
        from podlibre.ui.window import Chip

        loose = [w for w in inside
                 if not isinstance(w, QLabel) and not isinstance(w, Chip)]
        self.assertEqual(loose, [], "something is drawn between the steps")


    def test_redrawing_leaves_no_old_chips_behind(self):
        """deleteLater only schedules; the chips showed through each other."""
        window = self.window()
        rows = self.rows(window)        # one show; calling rows twice makes two
        window.top_bar.show_phases(rows)
        window.top_bar.show_phases(rows)
        texts = self.chips(window)
        self.assertEqual(len(texts), len(set(texts)))


    def chips(self, window):
        from podlibre.ui.window import Chip

        return [c.text() for c in window.top_bar._inner.findChildren(Chip)]

    def test_the_strip_is_not_titled(self):
        """It was labelled WORKFLOW, which is a word spent on something the
        row of steps under it already is -- and spent on the side the eye
        starts from, where the first step belongs."""
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        said = [label.text().strip().upper()
                for label in window.top_bar.findChildren(QLabel)]
        self.assertNotIn("WORKFLOW", said)
        # The arrow back is the only thing before the first step, and it
        # carries no words: it is a control for the row, not a label on it.
        drawn = widgets_in(window.top_bar._outer)
        self.assertEqual(drawn[:drawn.index(window.top_bar._scroll)],
                         [window.top_bar._back])


    def test_it_is_shown_on_the_show_page_as_well(self):
        """It was only on an episode, which is not the page you land on."""
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        window.show_page("show")
        self.assertFalse(window.top_bar.isHidden())

    def test_it_stays_over_every_page(self):
        """Where you are in the process is worth knowing on the Plugins screen
        too, and a strip that came and went shifted the page under the pointer."""
        window = self.window()
        window.top_bar.show_phases(self.rows(window))
        for page in ("shows", "home", "show", "workflow"):
            window.show_page(page)
            self.assertFalse(window.top_bar.isHidden(), page)


class TestWhatIsNotInTheSidebar(WindowTestCase):
    """The podcasts, and nothing else.

    Everything that is not one has somewhere better: Tasks, the Log and what
    is wrong are tabs on the drawer; bookmarks are a list in the top corner;
    Plugins and appearance are sections of Settings, behind the cog.
    """

    def test_neither_plugins_nor_settings_is_an_entry(self):
        window = self.window()
        said = self.sidebar_labels(window)
        for key in ("nav.plugins", "nav.settings", "nav.bookmarks"):
            self.assertNotIn(i18n.t(key), said, key)

    def test_the_cog_is_what_opens_them(self):
        window = self.window()
        window.header.settings_button.click()
        self.assertEqual(window.current_page(), "settings")

    def test_and_plugins_is_a_section_of_it(self):
        window = self.window()
        window.open_settings("nav.plugins")
        self.assertEqual(window.current_page(), "settings")
        self.assertIs(window.settings_page.stack.currentWidget(),
                      window.plugins_page)


class TestThereIsOnlyOneSidebar(WindowTestCase):
    """Settings used to put a second list of choices beside the first.

    A window has one column down the left. The page that comes with a list
    of its own puts it there, and the podcasts step aside while it is open.
    """

    def test_settings_puts_its_sections_down_the_left(self):
        window = self.window()
        window.open_settings()
        self.assertIs(window.sidebars.currentWidget(),
                      window.settings_page.sections)

    def test_and_leaving_brings_the_podcasts_back(self):
        window = self.window()
        window.open_settings()
        window.go_home()
        self.assertIs(window.sidebars.currentWidget(), window.sidebar)

    def test_the_page_itself_holds_only_the_pane(self):
        """The list is in the sidebar, so it must not also be in the page."""
        window = self.window()
        self.assertEqual(widgets_in(window.settings_page.layout()),
                         [window.settings_page.stack])

    def test_the_section_you_pick_is_still_the_pane_you_get(self):
        """The list changed places; it did not stop working."""
        window = self.window()
        window.open_settings()
        sections = window.settings_page.sections
        for row in range(sections.count()):
            sections.setCurrentRow(row)
            self.assertEqual(window.settings_page.stack.currentIndex(), row)


class TestThePrompt(WindowTestCase):
    """One field for where you are and for what you want next.

    A browser's address bar does both jobs with one control. It said where
    you are in a row of buttons and asked for things in a box that opened
    over the middle of the window; this is the two of them, in the place a
    reader of this screen already looks.
    """

    def test_it_says_where_you_are(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes")
        self.assertEqual(window.header.prompt.text(),
                         " \u203a ".join(window.header.trail()))

    def on_screen(self):
        """A window that is actually shown. Focus and visibility are not
        answered for the children of a hidden window."""
        window = self.window()
        window.resize(1100, 600)
        window.show()
        window.activateWindow()
        QApplication.processEvents()
        self.addCleanup(window.hide)
        return window

    def test_typing_in_it_opens_the_list(self):
        window = self.on_screen()
        self.assertFalse(window.palette.isVisible())
        self.typed(window, "tas")
        self.assertTrue(window.palette.isVisible())

    def test_and_what_is_typed_is_what_it_searches(self):
        window = self.window()
        import podlibre.__main__ as launcher

        launcher.build_registry(window)
        self.typed(window, "tasks")
        said = [window.palette.results.item(n).text()
                for n in range(window.palette.results.count())]
        self.assertTrue(any(i18n.t("command.tasks") in row for row in said),
                        said)

    def test_the_cursor_landing_in_it_empties_it(self):
        """What it was saying is where you already are. What is wanted is
        the next thing, and the placeholder is what offers it."""
        window = self.on_screen()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes")
        self.assertTrue(window.header.prompt.text())
        window.header.prompt.setFocus()
        QApplication.processEvents()
        self.assertEqual(window.header.prompt.text(), "")
        self.assertTrue(window.header.prompt.placeholderText())

    def test_and_what_it_was_saying_comes_back(self):
        """Emptying it is not forgetting it: leaving the field says where
        you are again."""
        window = self.on_screen()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes")
        was = window.header.prompt.text()
        window.header.prompt.setFocus()
        QApplication.processEvents()
        window.header.prompt.clearFocus()
        self.assertEqual(window.header.prompt.text(), was)

    def test_escape_puts_back_where_you_are(self):
        window = self.on_screen()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes")
        was = window.header.prompt.text()
        self.typed(window, "zzz")
        QTest.keyClick(window.header.prompt, Qt.Key.Key_Escape)
        self.assertFalse(window.palette.isVisible())
        self.assertEqual(window.header.prompt.text(), was)

    def test_and_so_does_leaving_it(self):
        """A click elsewhere is not a thing you should have to undo."""
        window = self.on_screen()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes")
        was = window.header.prompt.text()
        self.typed(window, "zzz")
        window.header.prompt.clearFocus()
        self.assertEqual(window.header.prompt.text(), was)

    def test_return_runs_what_is_picked(self):
        window = self.on_screen()
        ran = []
        window.registry.register("mine.thing", "A thing of mine",
                                 lambda: ran.append(True))
        self.typed(window, "a thing of mine")
        QTest.keyClick(window.header.prompt, Qt.Key.Key_Return)
        self.assertEqual(ran, [True])
        self.assertFalse(window.palette.isVisible())

    def test_the_arrows_walk_the_list_from_the_field(self):
        window = self.window()
        for n in range(3):
            window.registry.register(f"mine.{n}", f"Thing {n}", lambda: None)
        self.typed(window, "thing")
        first = window.palette.results.currentRow()
        QTest.keyClick(window.header.prompt, Qt.Key.Key_Down)
        self.assertGreater(window.palette.results.currentRow(), first)

    def test_the_keystroke_puts_the_cursor_in_it(self):
        window = self.on_screen()
        window.open_palette()
        self.assertTrue(window.header.prompt.hasFocus())

    def test_the_list_hangs_under_the_field(self):
        window = self.on_screen()
        window.open_palette()
        QApplication.processEvents()
        field = window.header.prompt
        self.assertGreaterEqual(window.palette.y(),
                                field.mapTo(window, QPoint(0, 0)).y())
        self.assertEqual(window.palette.x(),
                         field.mapTo(window, QPoint(0, 0)).x())

    def test_the_star_lives_in_the_field(self):
        """Where both browsers put it: it acts on what the field shows."""
        window = self.window()
        self.assertIn(window.header.bookmark_action,
                      window.header.prompt.actions())

    def test_and_is_dead_until_an_episode_is_open(self):
        window = self.window()
        self.assertFalse(window.header.bookmark_action.isEnabled())
        window.set_open_episode(3, "Pilot")
        self.assertTrue(window.header.bookmark_action.isEnabled())


class TestTheWindowDrawsItsOwnFrame(WindowTestCase):
    """One bar, not two.

    The system's title bar said the name of the application above a header
    that says where you are, which is a row of pixels spent on something
    the task switcher already has. Taking it away means carrying the three
    buttons it had, and giving back the moving and resizing it did.
    """

    def test_there_is_no_system_title_bar(self):
        window = self.window()
        self.assertTrue(window.windowFlags()
                        & Qt.WindowType.FramelessWindowHint)

    def test_the_header_carries_the_three_buttons(self):
        window = self.window()
        controls = window.header.controls
        for button in (controls.minimise, controls.maximise, controls.close):
            self.assertTrue(button.isEnabled())
            self.assertFalse(button.icon().isNull())

    def test_maximise_goes_both_ways(self):
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        window.header.controls.maximise.click()
        self.assertTrue(window.isMaximized())
        window.header.controls.maximise.click()
        self.assertFalse(window.isMaximized())

    def test_and_the_middle_button_says_which_way(self):
        """A button that does the opposite of what its mark says is worse
        than one with no mark."""
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        self.assertEqual(window.header.controls.maximise.property("icon_name"),
                         "maximise")
        window.header.controls.maximise.click()
        self.assertEqual(window.header.controls.maximise.property("icon_name"),
                         "restore")

    def test_a_double_click_on_the_bar_does_the_same(self):
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        QTest.mouseDClick(window.header, Qt.MouseButton.LeftButton)
        self.assertTrue(window.isMaximized())

    def test_close_shuts_the_window(self):
        window = self.window()
        window.show()
        window.header.controls.close.click()
        self.assertFalse(window.isVisible())

    def test_dragging_the_bar_moves_the_window(self):
        """Through the window manager where it will take it, and by hand
        where it will not -- so there is always a way to move the window."""
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        was = window.pos()
        QTest.mousePress(window.header, Qt.MouseButton.LeftButton,
                         pos=QPoint(window.header.width() // 2, 10))
        if window.header._dragged_from is None:
            self.skipTest("the window manager took the drag")
        QTest.mouseMove(window.header,
                        QPoint(window.header.width() // 2 + 40, 30))
        QApplication.processEvents()
        QTest.mouseRelease(window.header, Qt.MouseButton.LeftButton)
        self.assertNotEqual(window.pos(), was)

    def test_the_corner_can_be_pulled(self):
        """A window with no frame has no corner, so it is given one."""
        from PySide6.QtWidgets import QSizeGrip

        window = self.window()
        self.assertTrue(window.panel.handle.findChildren(QSizeGrip))

    def shown(self):
        """A window on screen at a size of its own, for the shape of it."""
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        window.resize(900, 600)
        QApplication.processEvents()
        return window

    def test_the_corners_are_cut_round(self):
        """A bare rectangle among the desktop's rounded windows reads as a
        window that has lost its frame.

        Asked of the shape that is rubbed out, which is what the cut is
        now: it used to be a mask, and a mask is one bit per pixel -- the
        curve came out as a staircase. How smooth the edge is belongs to
        `TestTheWindowsOwnCorners`, which counts the alpha along it.
        """
        from PySide6.QtCore import QPointF

        window = self.shown()
        inside = window.centralWidget()
        wedges = window._corners.wedges()
        self.assertTrue(wedges.contains(QPointF(0, 0)),
                        "the top left corner is square")
        self.assertTrue(wedges.contains(
            QPointF(inside.width() - 1, inside.height() - 1)),
            "the bottom right corner is square")
        self.assertFalse(wedges.contains(
            QPointF(inside.width() / 2, inside.height() / 2)))

    def test_and_the_cut_is_the_size_of_the_window(self):
        """It is made from the central widget's own rectangle, which is the
        thing that has to have been laid out first."""
        window = self.shown()
        window.resize(1000, 640)
        QApplication.processEvents()
        inside = window.centralWidget()
        self.assertEqual(window._corners.geometry(), inside.rect())

    def test_and_what_is_cut_away_is_see_through(self):
        """A cut corner on an opaque window would show the window's own
        colour, which is a notch rather than a rounded corner."""
        self.assertTrue(self.window().testAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground))

    def test_but_a_maximised_window_is_square(self):
        """There is no desktop in the corner of a maximised window, and the
        desktop squares its own windows for that reason."""
        window = self.shown()
        window.showMaximized()
        QApplication.processEvents()
        self.assertFalse(window._corners.isVisible())
        window.showNormal()
        QApplication.processEvents()
        self.assertTrue(window._corners.isVisible())

    def test_the_edges_are_for_resizing(self):
        """A press five pixels in is the window's, not the page's."""
        window = self.window()
        window.resize(900, 600)
        self.assertTrue(window._edge_at(QPoint(1, 300))
                        & Qt.Edge.LeftEdge)
        self.assertTrue(window._edge_at(QPoint(899, 599))
                        & Qt.Edge.BottomEdge)
        self.assertEqual(window._edge_at(QPoint(400, 300)), Qt.Edge(0))


class TestTheHomePage(WindowTestCase):
    """What Podlibre opens on, and what Home goes back to.

    A browser's home page, in the shape that works for one: the mark, the
    one or two things worth doing, the podcasts you were last in as cards,
    and a line of advice. Before there is anything in it, the cards are
    absent and what is left is where to start.
    """

    def test_the_podcasts_are_cards_on_it(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.assertIn("Ondes Courtes",
                      [line for card in self.cards(window)
                       for line in self.lines(card)])

    def test_pressing_one_asks_for_it_by_path(self):
        window = self.window(with_show=True)
        window.show_page("home")
        asked = []
        window.home_page.show_chosen.connect(asked.append)
        self.card_named(window, "Ondes Courtes").click()
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_every_card_carries_a_picture(self):
        """A home page of pictures is how a browser's is read; a card with
        no picture on it is a gap in the wall."""
        window = self.window(with_show=True)
        window.show_page("home")
        for card in self.cards(window):
            self.assertFalse(self.cover(card).isNull())

    def test_a_podcast_with_no_artwork_gets_the_mark_in_grey(self):
        """Grey, because it stands in for a picture rather than claiming to
        be one: a wall of tiles in Podlibre's pink would read as a wall of
        podcasts belonging to Podlibre."""
        window = self.window(with_show=True)
        window.show_page("home")
        image = self.cover(self.card_named(window, "Ondes Courtes")).toImage()
        coloured = [(x, y) for y in range(image.height())
                    for x in range(image.width())
                    if len({image.pixelColor(x, y).red(),
                            image.pixelColor(x, y).green(),
                            image.pixelColor(x, y).blue()}) > 1]
        self.assertEqual(coloured, [], "there is colour in the stand-in")

    def drawn(self, window, **card):
        """Draw the cards again with *card* standing for every podcast."""
        from podlibre.ui.screens import HomeCard

        window.home_page.contents_from = (
            lambda entries: ([HomeCard(**card)] * len(entries), ()))
        window.home_page.freshen()

    def test_and_a_podcast_with_artwork_gets_its_own(self):
        """And the card is drawn again when the picture appears: the
        library knows nothing about artwork, so nothing else would say
        that this page had changed."""
        from PySide6.QtGui import QColor, QPixmap

        window = self.window(with_show=True)
        window.show_page("home")
        cover = os.path.join(self.tmp, "cover.png")
        red = QPixmap(64, 64)
        red.fill(QColor("#ff0000"))
        self.assertTrue(red.save(cover))
        self.drawn(window, cover=cover)
        image = self.cover(self.card_named(window, "Ondes Courtes")).toImage()
        self.assertEqual(image.pixelColor(44, 44).name(), "#ff0000")

    def test_a_card_says_what_the_podcast_says_about_itself(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, description="Half an hour about radio.")
        self.assertIn("Half an hour about radio.",
                      self.lines(self.card_named(window, "Ondes Courtes")))

    def test_and_says_so_when_it_says_nothing(self):
        """An empty line where a description goes reads as a card that
        failed to draw."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, description="")
        self.assertIn(i18n.t("home.no_description"),
                      self.lines(self.card_named(window, "Ondes Courtes")))

    def test_it_counts_the_episodes_and_names_the_last_one(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, episodes=12, latest="Le son du silence")
        said = self.lines(self.card_named(window, "Ondes Courtes"))
        self.assertIn(i18n.t("home.episodes", count=12) + " \u00b7 "
                      "Le son du silence", said)

    def test_one_episode_is_not_said_as_one_episodes(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, episodes=1, latest="Pilot")
        self.assertIn(i18n.t("home.one_episode") + " \u00b7 Pilot",
                      self.lines(self.card_named(window, "Ondes Courtes")))

    def test_a_podcast_with_no_episodes_says_that_instead(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, episodes=0)
        self.assertIn(i18n.t("workflow.no_episodes"),
                      self.lines(self.card_named(window, "Ondes Courtes")))

    #: A workflow longer than the seven marks a card used to show.
    A_WORKFLOW = (Step("done", "Import audio", "upload", "import_audio"),
                  Step("done", "Reduce noise", "wave", "reduce_noise"),
                  Step("done", "Normalise", "meter", "normalise_loudness"),
                  Step("ongoing", "Transcribe", "text", "transcribe"),
                  Step("ready", "Metadata", "tag", "describe_episode"),
                  Step("not_ready", "Chapters", "listing", "add_chapters"),
                  Step("not_ready", "Show notes", "pencil", "write_notes"),
                  Step("not_ready", "Export", "save", "export_episode"),
                  Step("not_ready", "Publish", "rss", "publish_show"))

    def test_a_card_carries_a_mark_for_every_step(self):
        """Every one of them. It was the first seven and then "+4", which
        is a card that makes you open the podcast to find out what is
        left."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=self.A_WORKFLOW)
        marks = self.marks(self.card_named(window, "Ondes Courtes"))
        self.assertEqual(len(marks), len(self.A_WORKFLOW))
        self.assertIn("Reduce noise", marks[1].toolTip())

    def test_and_each_mark_is_that_step_s_own_icon(self):
        """A row of eleven copies of one glyph says how far the work has
        got and nothing about what the work is."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=self.A_WORKFLOW)
        marks = self.marks(self.card_named(window, "Ondes Courtes"))
        drawn = [self.glyph(one) for one in marks]
        self.assertNotEqual(drawn[0], drawn[4], "two steps, one glyph")

    def test_and_its_colour_is_the_state_it_is_in(self):
        """Which is what the row is for: the done ones, the one being
        worked on, and the ones that cannot start yet, in order."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=(Step("done", "Import audio", "upload", "a"),
                                  Step("not_ready", "Import audio",
                                       "upload", "a")))
        done, waiting = self.marks(self.card_named(window, "Ondes Courtes"))
        self.assertNotEqual(self.glyph(done), self.glyph(waiting),
                            "one glyph in two states, drawn the same")

    def test_pressing_a_mark_asks_for_that_step(self):
        """The marks say where the work has got to, so the thing to do with
        one is the work it stands for."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=self.A_WORKFLOW)
        asked = []
        window.home_page.show_step_chosen.connect(
            lambda path, which: asked.append((path, which)))
        self.marks(self.card_named(window, "Ondes Courtes"))[4].click()
        self.assertEqual(asked, [(os.path.join(self.tmp, "Ondes Courtes"),
                                  "describe_episode")])

    def test_and_pressing_one_does_not_also_open_the_podcast(self):
        """The mark is inside the card, and the card is a button too."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=self.A_WORKFLOW)
        opened = []
        window.home_page.show_chosen.connect(opened.append)
        self.marks(self.card_named(window, "Ondes Courtes"))[0].click()
        self.assertEqual(opened, [])

    def test_a_mark_with_no_step_behind_it_is_not_a_control(self):
        """A window built without the launcher draws the marks and they are
        a drawing: a button that does nothing is worse than a picture."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=(Step("done", "Import audio", "upload"),))
        mark, = self.marks(self.card_named(window, "Ondes Courtes"))
        self.assertFalse(mark.isEnabled())

    def test_and_the_tooltip_says_which_step_and_how_it_is_going(self):
        """The words are on the tooltip, because nine of them under nine
        marks is a card nobody reads."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, steps=self.A_WORKFLOW)
        marks = self.marks(self.card_named(window, "Ondes Courtes"))
        self.assertIn("Transcribe", marks[3].toolTip())
        self.assertIn(i18n.t("workflow.ongoing"), marks[3].toolTip())

    def test_the_cards_fill_the_width_they_are_given(self):
        """Three to a row at most, and fewer in a narrow window: a grid
        that keeps three columns in a window with room for one draws two of
        them off the edge."""
        window = self.window(with_show=True)
        for name in ("Second", "Third", "Fourth"):
            self.library.create(os.path.join(self.tmp, name), name)
        window.refresh_sidebar()
        window.show_page("home")
        window.show()
        self.addCleanup(window.hide)
        home = window.home_page

        window.resize(1400, 700)
        QApplication.processEvents()
        self.assertEqual(home._across(), home.ACROSS)
        self.assertEqual(home._recent.itemAtPosition(0, 2).widget(),
                         self.cards(window)[2])

        window.resize(700, 700)
        QApplication.processEvents()
        self.assertEqual(home._across(), 1)
        self.assertEqual(home._recent.itemAtPosition(2, 0).widget(),
                         self.cards(window)[2])

    def tip(self, window):
        """The box the tip is in, which is as wide as the foot of the page."""
        box, = [frame for frame in window.home_page.findChildren(QFrame)
                if frame.objectName() == "HomeTip"]
        return box

    def test_the_tip_is_as_wide_as_the_wall_of_cards(self):
        """It was set in the narrow column the sentences at the top of the
        page are in, and under a wall three cards wide a box of 460 read as
        one that had failed to fill."""
        window = self.window(with_show=True)
        for name in ("Second", "Third"):
            self.library.create(os.path.join(self.tmp, name), name)
        window.refresh_sidebar()
        window.show_page("home")
        window.show()
        self.addCleanup(window.hide)
        home = window.home_page

        window.resize(1400, 700)
        QApplication.processEvents()
        wall = home.ACROSS * home.CARD + (home.ACROSS - 1) * home.GAP
        self.assertEqual(self.tip(window).width(), wall)
        self.assertGreater(wall, home.COLUMN)

    def test_and_its_words_are_asked_again_when_the_box_widens(self):
        """A word-wrapped label is told how tall it is at the width it had,
        and is never asked again: a tip that needed three lines in the
        column keeps all three lines' worth of room in a box twice as
        wide, as a sentence with a hole under it."""
        window = self.window(with_show=True)
        for name in ("Second", "Third"):
            self.library.create(os.path.join(self.tmp, name), name)
        window.refresh_sidebar()
        window.show_page("home")
        window.show()
        self.addCleanup(window.hide)
        home = window.home_page

        # Narrow first, so the foot is the column and the tip wraps in it.
        window.resize(700, 700)
        QApplication.processEvents()
        home._tip.setText(
            "Every step of the workflow is a page, and every page is a "
            "plugin, so a workflow is a list of the things you want done "
            "and the order you want them done in.")
        home._fit_tip()
        in_the_column = home._tip.height()

        window.resize(1400, 700)
        QApplication.processEvents()
        self.assertLess(home._tip.height(), in_the_column)

    def test_but_it_stays_in_the_column_when_there_are_no_cards(self):
        """Then the sentences are the page, and the tip belongs with
        them."""
        window = self.window()
        window.show_page("home")
        window.show()
        self.addCleanup(window.hide)
        window.resize(1400, 700)
        QApplication.processEvents()
        self.assertEqual(self.tip(window).width(), window.home_page.COLUMN)

    def pointer_on(self, card, there: bool) -> None:
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QEnterEvent

        if there:
            here = QPointF(1.0, 1.0)
            card.enterEvent(QEnterEvent(here, here, here))
        else:
            card.leaveEvent(None)

    def test_a_card_can_be_pinned(self):
        """So that a morning's worth of opening other podcasts does not
        push it off the page."""
        window = self.window(with_show=True)
        window.show_page("home")
        asked = []
        window.home_page.show_pinned.connect(
            lambda path, on: asked.append((path, on)))
        card = self.card_named(window, "Ondes Courtes")
        pin, _cross = self.pin_and_cross(card)
        pin.click()
        self.assertEqual(
            asked, [(os.path.join(self.tmp, "Ondes Courtes"), True)])

    def test_and_taken_off_the_page(self):
        window = self.window(with_show=True)
        window.show_page("home")
        asked = []
        window.home_page.show_forgotten.connect(asked.append)
        _pin, cross = self.pin_and_cross(
            self.card_named(window, "Ondes Courtes"))
        cross.click()
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_the_two_buttons_wait_for_the_pointer(self):
        """A card is a thing to press, not a thing with buttons on it. The
        room for them is held either way, so nothing moves when they
        appear."""
        window = self.window(with_show=True)
        window.show_page("home")
        card = self.card_named(window, "Ondes Courtes")
        pin, cross = self.pin_and_cross(card)
        self.assertFalse(pin.isVisibleTo(card))
        self.assertFalse(cross.isVisibleTo(card))
        self.pointer_on(card, True)
        self.assertTrue(pin.isVisibleTo(card))
        self.assertTrue(cross.isVisibleTo(card))
        self.pointer_on(card, False)
        self.assertFalse(cross.isVisibleTo(card))

    def test_but_a_pinned_card_shows_its_pin_always(self):
        """Being able to see which things are pinned is the whole point of
        pinning them."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, pinned=True)
        card = self.card_named(window, "Ondes Courtes")
        pin, cross = self.pin_and_cross(card)
        self.assertTrue(pin.isVisibleTo(card))
        self.assertFalse(cross.isVisibleTo(card))
        self.assertEqual(pin.toolTip(), i18n.t("home.unpin"))

    def test_an_empty_library_has_no_cards_and_no_heading(self):
        """What is left is the status page: a mark, a sentence, and the
        ways into Podlibre itself. Where to start is on the strip above it,
        which is the application's own workflow."""
        window = self.window()
        window.show_page("home")
        said = [b.text() for b in window.home_page.findChildren(QPushButton)]
        self.assertEqual(said, [i18n.t("nav.settings"),
                                i18n.t("nav.plugins"),
                                i18n.t("nav.docs")])
        self.assertEqual(self.cards(window), [])
        self.assertFalse(window.home_page._recent_heading.isVisibleTo(
            window.home_page))

    def test_the_first_line_is_the_name_and_the_official_baseline(self):
        """The same sentence the About window carries. It used to be a line
        written for this screen alone, which is a thing nobody else says
        about Podlibre."""
        window = self.window()
        window.show_page("home")
        said = [label.text()
                for label in window.home_page.findChildren(QLabel)]
        self.assertIn(i18n.t("app.name"), said)
        self.assertIn(i18n.t("about.blurb"), said)

    def test_it_says_which_build_this_is(self):
        """A build in heavy development is one where the answer to "what
        are you running?" matters in every conversation."""
        from podlibre import __version__

        window = self.window()
        window.show_page("home")
        said = [label.text()
                for label in window.home_page.findChildren(QLabel)]
        self.assertIn(i18n.t("about.version", version=__version__), said)

    def test_the_project_can_say_something_about_this_build(self):
        window = self.window()
        window.show_page("home")
        box, = [frame for frame in window.home_page.findChildren(QFrame)
                if frame.objectName() == "HomeNotice"]
        self.assertFalse(box.isVisibleTo(window.home_page))

        window.home_page.show_notice("Not production ready.")
        self.assertTrue(box.isVisibleTo(window.home_page))
        self.assertIn("Not production ready.",
                      [label.text() for label in box.findChildren(QLabel)])

    def test_and_nothing_to_say_is_no_box_at_all(self):
        """A box saying nothing is worse than no box."""
        window = self.window()
        window.show_page("home")
        box, = [frame for frame in window.home_page.findChildren(QFrame)
                if frame.objectName() == "HomeNotice"]
        window.home_page.show_notice("Something.")
        window.home_page.show_notice("")
        self.assertFalse(box.isVisibleTo(window.home_page))

    def test_the_addresses_in_it_are_links(self):
        """A notice that says where to come and help is a notice with a URL
        in it, and a URL you have to retype is not an invitation."""
        window = self.window()
        window.show_page("home")
        window.home_page.show_notice(
            "Come and build with us: https://codeberg.org/adaures/Podlibre")
        said = window.home_page._notice_word.text()
        self.assertIn('href="https://codeberg.org/adaures/Podlibre"', said)
        self.assertTrue(window.home_page._notice_word.openExternalLinks())

    def test_but_the_words_themselves_cannot_carry_markup(self):
        """They come from a file on a server, and nothing in that file
        should get to decide how this label is drawn."""
        window = self.window()
        window.show_page("home")
        window.home_page.show_notice("<b>shouting</b> about the build")
        said = window.home_page._notice_word.text()
        self.assertIn("&lt;b&gt;shouting&lt;/b&gt;", said)

    def test_and_a_link_never_says_one_address_and_goes_to_another(self):
        """The oldest trick there is, and this text arrives over the
        network."""
        window = self.window()
        window.show_page("home")
        window.home_page.show_notice(
            '<a href="https://example.invalid/">https://docs.podlibre.org/</a>')
        said = window.home_page._notice_word.text()
        anchors = re.findall(r'<a href="([^"]+)"[^>]*>(.*?)</a>', said)
        self.assertTrue(anchors)
        for where, shown in anchors:
            self.assertEqual(where, shown)

    def test_a_full_stop_after_an_address_is_not_part_of_it(self):
        window = self.window()
        window.show_page("home")
        window.home_page.show_notice("Read https://docs.podlibre.org/.")
        self.assertIn('href="https://docs.podlibre.org/"',
                      window.home_page._notice_word.text())

    def test_a_longer_notice_is_given_the_room_its_lines_need(self):
        """The same trap the tip fell into: a word-wrapped label keeps the
        height it was given, and its minimum clamps what it answers next."""
        window = self.window()
        window.show_page("home")
        page = window.home_page
        page.show_notice("A short one.")
        short = page._notice_word.height()
        page.show_notice(" ".join(["Podlibre is in heavy development."] * 6))
        self.assertGreater(page._notice_word.height(), short)

    def test_a_podcast_card_offers_a_new_episode(self):
        """The thing somebody comes to a podcast to do, and it was behind
        opening the podcast first."""
        window = self.window(with_show=True)
        window.show_page("home")
        card = self.card_named(window, "Ondes Courtes")
        plus, pin, cross = self.tools(card)
        self.assertEqual(plus.toolTip(), i18n.t("command.new_episode"))

        asked = []
        window.home_page.episode_wanted.connect(asked.append)
        plus.click()
        self.assertEqual(asked, [os.path.join(self.tmp, "Ondes Courtes")])

    def test_but_an_episode_card_does_not(self):
        """An episode has no episodes of its own."""
        from podlibre.ui.screens import HomeEpisode

        window = self.window(with_show=True)
        window.show_page("home")
        window.home_page.contents_from = lambda entries: (
            [None] * len(entries),
            (HomeEpisode(title="Le son du silence", show="Ondes Courtes",
                         path=os.path.join(self.tmp, "Ondes Courtes"),
                         episode_id=1),))
        window.home_page.freshen()
        card, = widgets_in(window.home_page._episodes)
        self.assertEqual(len(self.tools(card)), 2)

    def test_and_the_plus_waits_for_the_pointer_like_the_others(self):
        window = self.window(with_show=True)
        window.show_page("home")
        window.show()
        self.addCleanup(window.hide)
        card = self.card_named(window, "Ondes Courtes")
        plus = self.tools(card)[0]
        self.assertFalse(plus.isVisibleTo(card))
        self.pointer_on(card, True)
        self.assertTrue(plus.isVisibleTo(card))

    def shortcut(self, window, label: str):
        button, = [b for b in window.home_page.findChildren(QPushButton)
                   if b.text() == label]
        return button

    def test_and_a_way_to_the_manual(self):
        """A link inside the notice is a link you have to read the notice
        to find, and the notice can say anything."""
        from podlibre.ui.screens import DOCUMENTATION

        window = self.window()
        window.show_page("home")
        self.assertTrue(self.shortcut(window, i18n.t("nav.docs")))
        self.assertEqual(DOCUMENTATION, "https://docs.podlibre.org/")

    def test_it_offers_a_way_into_settings_and_into_plugins(self):
        """Settings is behind the cog and Plugins is a section inside it, so
        what is plugged in was three clicks from the page you land on."""
        window = self.window()
        window.show_page("home")
        self.shortcut(window, i18n.t("nav.settings")).click()
        self.assertEqual(window.current_page(), "settings")

    def test_and_each_opens_the_section_it_is_named_after(self):
        """Two buttons with different words that open the same thing read
        as a mistake."""
        from podlibre.ui.screens import PreferencesScreen
        from podlibre.ui.theme import Theme

        window = self.window()
        window.settings_page.add_pane(
            "prefs.title",
            PreferencesScreen({"light": Theme("light", "Light", {})},
                              {"en": "English"}), first=True)
        window.show_page("home")

        self.shortcut(window, i18n.t("nav.plugins")).click()
        self.assertEqual(window.settings_page.sections.currentItem().text(),
                         i18n.t("nav.plugins"))

        window.show_page("home")
        self.shortcut(window, i18n.t("nav.settings")).click()
        self.assertEqual(window.settings_page.sections.currentItem().text(),
                         i18n.t("prefs.title"))

    def test_a_podcast_made_now_is_on_it_when_you_come_back(self):
        window = self.window()
        window.show_page("home")
        window.show()                       # the page somebody is looking at
        self.addCleanup(window.hide)
        self.library.create(os.path.join(self.tmp, "Later"), "Later")
        window.refresh_sidebar()
        self.assertIn("Later", [line for card in self.cards(window)
                                for line in self.lines(card)])

    def test_it_carries_a_tip(self):
        window = self.window()
        window.show_page("home")
        said = window.home_page._tip.text()
        self.assertTrue(said)
        self.assertIn(said, [i18n.t(f"home.tip.{n}") for n in
                             range(1, window.home_page.TIPS + 1)])

    def test_a_library_that_will_not_read_still_draws_the_page(self):
        def angry():
            raise OSError("the library file is locked")

        window = self.window()
        window.home_page.shows_from = angry
        window.show_page("home")            # must not raise
        self.assertTrue(window.home_page._tip.text())


class TestTheEpisodesOnTheHomePage(WindowTestCase):
    """A podcast is where the work lives; an episode is where it is done.

    The page somebody lands on every morning offers both: the podcasts, and
    under them the episodes worked on most recently, across the whole
    library. Neither the sidebar nor a podcast's own page can give that
    list -- each of them knows about one podcast at a time.
    """

    def episodes(self, window) -> list:
        """The episode cards, which are the second wall on the page."""
        return widgets_in(window.home_page._episodes)

    def drawn(self, window, *episodes):
        """Draw the page again with *episodes* under the podcasts."""
        window.home_page.contents_from = (
            lambda entries: ([None] * len(entries), episodes))
        window.home_page.freshen()

    def an_episode(self, **said):
        from podlibre.ui.screens import HomeEpisode

        return HomeEpisode(**{"title": "Le son du silence",
                              "show": "Ondes Courtes",
                              "path": os.path.join(self.tmp, "Ondes Courtes"),
                              "episode_id": 1, **said})

    def test_the_episodes_are_cards_under_the_podcasts(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, self.an_episode())
        card, = self.episodes(window)
        self.assertIn("Le son du silence", self.lines(card))
        self.assertIn("Ondes Courtes", self.lines(card))

    def test_each_says_how_far_that_episode_has_got(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, self.an_episode(
            steps=(Step("done", "Import audio", "upload", "import_audio"),
                   Step("ready", "Reduce noise", "wave", "reduce_noise"))))
        card, = self.episodes(window)
        marks = self.marks(card)
        self.assertEqual(len(marks), 2)
        self.assertIn("Reduce noise", marks[1].toolTip())

    def test_pressing_a_mark_asks_for_that_episode_at_that_step(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, self.an_episode(
            episode_id=7,
            steps=(Step("ready", "Metadata", "tag", "describe_episode"),)))
        asked = []
        window.home_page.episode_step_chosen.connect(
            lambda path, episode, which: asked.append((episode, which)))
        card, = self.episodes(window)
        self.marks(card)[0].click()
        self.assertEqual(asked, [(7, "describe_episode")])

    def test_pressing_one_asks_for_that_episode(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, self.an_episode(episode_id=7))
        asked = []
        window.home_page.episode_chosen.connect(
            lambda path, which: asked.append((path, which)))
        self.episodes(window)[0].click()
        self.assertEqual(asked, [(os.path.join(self.tmp, "Ondes Courtes"), 7)])

    def test_an_untitled_episode_is_still_named(self):
        """A card with nothing on the line where the title goes reads as a
        card that failed to draw."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, self.an_episode(title=""))
        self.assertIn(i18n.t("episode.untitled"),
                      self.lines(self.episodes(window)[0]))

    def test_an_episode_can_be_pinned_and_taken_off_too(self):
        """The same two buttons, carrying which episode as well as which
        podcast."""
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window, self.an_episode(episode_id=4))
        pinned, forgotten = [], []
        window.home_page.episode_pinned.connect(
            lambda path, which, on: pinned.append((path, which, on)))
        window.home_page.episode_forgotten.connect(
            lambda path, which: forgotten.append((path, which)))
        pin, cross = self.pin_and_cross(self.episodes(window)[0])
        pin.click()
        cross.click()
        here = os.path.join(self.tmp, "Ondes Courtes")
        self.assertEqual(pinned, [(here, 4, True)])
        self.assertEqual(forgotten, [(here, 4)])

    def test_with_no_episodes_the_heading_goes_too(self):
        window = self.window(with_show=True)
        window.show_page("home")
        self.drawn(window)
        self.assertEqual(self.episodes(window), [])
        self.assertFalse(window.home_page._episodes_heading.isVisibleTo(
            window.home_page))


class TestTheHomePageKeepsUp(WindowTestCase):
    """What happened while another page was on screen is there when the
    home page is looked at again.

    Making an episode does not touch the library, so nothing used to tell
    the page about it: the episode appeared the next time Podlibre was
    started and not before.
    """

    def launcher(self):
        import podlibre.__main__ as launcher

        return launcher

    def a_show(self, name: str = "Ondes"):
        path = os.path.join(self.tmp, name)
        show = Show.create(path, name)
        self.addCleanup(show.close)
        self.library.add(path, name)
        return show

    def wired(self):
        """A window with the home page's hooks on it, as the launcher wires
        them: the page reads the show files through the launcher's own one
        pass over them."""
        from podlibre.ui.recents import Recents

        window = self.window()
        window.recents = Recents()
        window.home_page.shows_from = lambda: window.recents.choose(
            self.library.all(), lambda entry: entry.path, 6)
        window.home_page.contents_from = (
            lambda entries: self.launcher().home_contents(window, entries))
        return window

    def episode_cards(self, window) -> list:
        return widgets_in(window.home_page._episodes)

    def said_on_the_episodes(self, window) -> list:
        return [text for card in self.episode_cards(window)
                for text in self.lines(card)]

    def test_an_episode_made_on_another_page_is_on_it_when_it_is_opened(self):
        show = self.a_show()
        window = self.wired()
        window.show_page("home")
        self.assertEqual(self.episode_cards(window), [])

        self.launcher().new_episode(window, show)
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        window.show_page("home")
        self.assertIn(i18n.t("episode.numbered", number=1),
                      self.said_on_the_episodes(window))

    def test_and_one_made_while_it_is_on_screen_appears_at_once(self):
        """Nothing navigates away here: the page is the one being looked
        at, so it is drawn rather than only noted."""
        show = self.a_show()
        window = self.wired()
        window.show_page("home")
        show.add_episode("Le son du silence")
        window.note_library_change()
        self.assertIn("Le son du silence", self.said_on_the_episodes(window))

    def test_opening_an_episode_moves_it_to_the_front(self):
        """The order the page draws in is the order things were opened in,
        and opening one is a change to that order like any other."""
        show = self.a_show()
        first = show.add_episode("First")
        show.add_episode("Second")
        window = self.wired()
        window.show_page("home")
        self.launcher().open_episode(window, show, first.id)
        window.show_page("home")
        said = [self.lines(card)[0] for card in self.episode_cards(window)]
        self.assertEqual(said[0], "First")


class TestTheCogGoesBothWays(WindowTestCase):
    """The cog is the way into Settings, so it is the way out.

    Changing a theme and then having to find the episode you were halfway
    through is the kind of small thing that makes a window feel like
    somewhere you can be lost.
    """

    def cog(self, window):
        return window.header.settings_button

    def test_pressing_it_opens_settings(self):
        window = self.window()
        window.show_page("shows")
        self.cog(window).click()
        self.assertEqual(window.current_page(), "settings")

    def test_and_pressing_it_again_goes_back_where_you_were(self):
        window = self.window()
        window.show_page("shows")
        self.cog(window).click()
        self.cog(window).click()
        self.assertEqual(window.current_page(), "shows")

    def test_a_third_press_opens_it_again(self):
        """It is a way in and a way out, not a one-time trick."""
        window = self.window()
        window.show_page("shows")
        for _ in range(3):
            self.cog(window).click()
        self.assertEqual(window.current_page(), "settings")

    def test_with_nowhere_to_go_back_to_it_goes_home(self):
        """A cog that does nothing on the second press reads as a cog that
        is broken."""
        window = self.window()
        window.open_settings()
        window._history.clear()
        self.cog(window).click()
        self.assertEqual(window.current_page(), "home")

    def test_the_home_page_buttons_go_in_as_well(self):
        """They are on the home page, so they are never the way out: by
        the time Settings is open they are not on screen."""
        window = self.window()
        window.show_page("home")
        button, = [one for one in window.home_page.findChildren(QPushButton)
                   if one.text() == i18n.t("nav.plugins")]
        button.click()
        self.assertEqual(window.current_page(), "settings")


class TestWherePodlibreOpens(WindowTestCase):
    """The home page, or whatever was open when it was last closed.

    The home page by default, because it is the page that says what to do
    next; the other is for somebody who works on one thing for a week and
    wants it in front of them.
    """

    def launcher(self):
        import podlibre.__main__ as launcher

        return launcher

    def test_the_window_keeps_the_page_you_are_on(self):
        window = self.window()
        window.show_page("shows")
        self.assertEqual(QSettings().value("ui/last_page"), "shows")

    def test_by_default_it_is_the_home_page(self):
        self.assertEqual(self.launcher().where_to_open(), "home")

    def test_unless_the_setting_says_otherwise(self):
        from podlibre.ui.recents import OPEN_ON

        QSettings().setValue(OPEN_ON, "last")
        self.assertEqual(self.launcher().where_to_open(), "last")

    def with_a_podcast(self, window):
        from podlibre.ui.recents import Recents

        path = os.path.join(self.tmp, "Ondes")
        show = Show.create(path, "Ondes")
        show.close()
        self.library.add(path, "Ondes")
        window.recents = Recents()
        return path

    def test_a_full_library_still_opens_on_the_home_page(self):
        """The setting only ever chose whether a podcast was opened on top
        of All shows: a launch with anything at all in the library landed
        there, so choosing the home page did nothing at all."""
        from podlibre.ui.recents import Recents

        window = self.window(with_show=True)
        window.recents = Recents()
        window.show_page("shows")                   # where the last run was
        self.launcher().start_at(window, None)
        self.assertEqual(window.current_page(), "home")

    def test_and_on_where_you_left_off_when_that_is_what_was_asked_for(self):
        from podlibre.ui.recents import OPEN_ON

        window = self.window()
        path = self.with_a_podcast(window)
        window.recents.opened(path)
        QSettings().setValue(OPEN_ON, "last")
        self.launcher().start_at(window, None)
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        self.assertEqual(window.current_show.directory, path)

    def test_a_podcast_named_on_the_command_line_wins_over_both(self):
        """Asking for one by name is asking for that one, whatever the
        setting says about where Podlibre usually starts."""
        from podlibre.ui.recents import OPEN_ON

        window = self.window()
        path = self.with_a_podcast(window)
        other = os.path.join(self.tmp, "Micros")
        Show.create(other, "Micros").close()
        window.recents.opened(other)                # where you left off
        QSettings().setValue(OPEN_ON, "last")

        show = Show.open(path)
        self.addCleanup(show.close)
        self.launcher().start_at(window, show)
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        # Resuming opens a podcast and attaches it; drawing the named one
        # does not, so this says which of the two happened.
        self.assertIsNone(window.current_show)
        self.assertNotEqual(window.current_page(), "home")

    def test_resuming_opens_what_was_open(self):
        window = self.window()
        path = self.with_a_podcast(window)
        window.recents.opened(path)
        self.launcher().resume(window)
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        self.assertIsNotNone(window.current_show)
        self.assertEqual(window.current_show.directory, path)

    def test_and_the_page_you_were_on(self):
        window = self.window()
        path = self.with_a_podcast(window)
        window.recents.opened(path)
        QSettings().setValue("ui/last_page", "shows")
        self.launcher().resume(window)
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        self.assertEqual(window.current_page(), "shows")

    def test_a_podcast_that_has_gone_is_not_an_error(self):
        """A folder can be deleted, or be on a drive that is not plugged in
        this morning. Then Podlibre opens where it always does."""
        from podlibre.ui.recents import Recents

        window = self.window()
        window.recents = Recents()
        window.recents.opened(os.path.join(self.tmp, "not-there"))
        self.launcher().resume(window)              # must not raise
        self.assertEqual(window.current_page(), "home")

    def test_nothing_opened_yet_is_not_an_error_either(self):
        from podlibre.ui.recents import Recents

        window = self.window()
        window.recents = Recents()
        self.launcher().resume(window)
        self.assertEqual(window.current_page(), "home")

    def test_the_choice_is_on_the_settings_page(self):
        from podlibre.ui.screens import PreferencesScreen
        from podlibre.ui.theme import Theme

        screen = PreferencesScreen({"light": Theme("light", "Light", {})},
                                   {"en": "English"})
        said = [button.text() for button in screen.findChildren(QPushButton)]
        self.assertIn(i18n.t("prefs.start_home"), said)
        self.assertIn(i18n.t("prefs.start_last"), said)

    def test_and_choosing_one_says_so(self):
        from podlibre.ui.screens import PreferencesScreen
        from podlibre.ui.theme import Theme

        screen = PreferencesScreen({"light": Theme("light", "Light", {})},
                                   {"en": "English"})
        asked = []
        screen.start_chosen.connect(asked.append)
        where, = [button for button in screen.findChildren(QPushButton)
                  if button.text() == i18n.t("prefs.start_last")]
        where.click()
        self.assertEqual(asked, ["last"])

    def the_screen(self, start: str = "home"):
        """The settings screen, and its two start buttons by name."""
        from podlibre.ui.screens import PreferencesScreen
        from podlibre.ui.theme import Theme

        screen = PreferencesScreen({"light": Theme("light", "Light", {})},
                                   {"en": "English"}, start=start)
        self.addCleanup(screen.deleteLater)
        buttons = {button.text(): button
                   for button in screen.findChildren(QPushButton)}
        return screen, (buttons[i18n.t("prefs.start_home")],
                        buttons[i18n.t("prefs.start_last")])

    def test_the_option_in_force_is_the_one_that_looks_chosen(self):
        """The two were a pair of switches rather than one choice:
        choosing the other left both of them looking chosen, which reads as
        a setting that did not take."""
        screen, (home, last) = self.the_screen(start="last")
        home.click()
        screen.chose(start="home")                  # what the launcher does
        self.assertTrue(home.isChecked())
        self.assertFalse(last.isChecked())
        self.assertEqual(home.property("variant"), "primary")
        self.assertIsNone(last.property("variant"))

    def test_and_pressing_the_chosen_one_leaves_it_chosen(self):
        """A checkable button on its own unchecks when it is pressed again,
        so pressing the option already in force left neither of them
        looking chosen at all."""
        screen, (home, _last) = self.the_screen(start="home")
        home.click()
        self.assertTrue(home.isChecked())
        self.assertEqual(home.property("variant"), "primary")

    def test_choosing_the_home_page_is_what_podlibre_then_opens_on(self):
        """End to end, because every part of this worked on its own and the
        setting still could not be changed from the screen it is on."""
        from podlibre.ui.recents import OPEN_ON
        from podlibre.ui.theme import Theme

        QSettings().setValue(OPEN_ON, "last")
        window = self.window()
        self.launcher().add_settings(
            self.app, window, {"light": Theme("light", "Light", {})}, "light")
        home, = [button
                 for button in window.settings_page.findChildren(QPushButton)
                 if button.text() == i18n.t("prefs.start_home")]
        home.click()
        self.assertEqual(self.launcher().where_to_open(), "home")
        self.assertTrue(home.isChecked())


class TestHowLargeTheTextIsIsASetting(WindowTestCase):
    """Ten points is what the interface was drawn against, and too small for
    some readers. The whole of it follows the choice, not the body text alone.
    """

    def launcher(self):
        import podlibre.__main__ as launcher

        return launcher

    def shipped(self) -> dict:
        from podlibre import paths as _paths
        from podlibre.ui import theme as theming

        return theming.discover(_paths.THEMES)

    def settings(self):
        """The real Settings page, wired by the launcher.

        The application's font and sheet are put back afterwards: they belong
        to the process, and a test that leaves them larger leaves every test
        after it measuring a different window.
        """
        from PySide6.QtGui import QFont

        was = QFont(self.app.font()), self.app.styleSheet()
        self.addCleanup(self.app.setStyleSheet, was[1])
        self.addCleanup(self.app.setFont, was[0])
        window = self.window()
        self.launcher().add_settings(self.app, window, self.shipped(), "light")
        return window

    def button(self, window, named: str):
        found, = [b for b in window.settings_page.findChildren(QPushButton)
                  if b.text() == i18n.t(f"prefs.text_{named}")]
        return found

    def test_the_four_sizes_are_offered(self):
        window = self.settings()
        for named in ("small", "normal", "large", "larger"):
            self.assertTrue(self.button(window, named).isEnabled(), named)

    def test_choosing_one_draws_everything_at_it(self):
        """The application font, for what the sheet does not name -- a menu, a
        dialog, a plugin's own widget -- and the sheet, for the rest."""
        window = self.settings()
        self.button(window, "larger").click()
        self.assertEqual(self.app.font().pointSizeF(), 14.0)
        # 14 * 1.7: the screen titles went with it.
        self.assertIn("font-size: 23.8pt", self.app.styleSheet())
        self.assertNotIn("font-size: 17.0pt", self.app.styleSheet())

    def test_and_it_is_what_the_next_launch_opens_at(self):
        from podlibre.ui.recents import TEXT_SIZE

        window = self.settings()
        self.button(window, "large").click()
        self.assertEqual(QSettings().value(TEXT_SIZE), "large")
        self.assertEqual(self.launcher().text_size(), "large")

    def test_the_one_in_force_is_the_one_that_looks_chosen(self):
        window = self.settings()
        self.button(window, "small").click()
        self.assertTrue(self.button(window, "small").isChecked())
        self.assertEqual(self.button(window, "small").property("variant"),
                         "primary")
        self.assertFalse(self.button(window, "normal").isChecked())

    def test_a_size_nobody_recognises_reads_as_the_usual_one(self):
        """A hand-edited settings file should not start a window
        with no font at all."""
        from podlibre.ui.recents import TEXT_SIZE

        QSettings().setValue(TEXT_SIZE, "enormous")
        self.assertEqual(self.launcher().text_size(), "normal")


class TestTheThemeAndTheLanguageAreRemembered(WindowTestCase):
    """Both were applied and then forgotten: a window opened in French came
    back in English, and a dark theme came back light.

    The choice is read ahead of the default and behind the command line,
    which is for one run and must not overwrite what the user chose.
    """

    def launcher(self):
        import podlibre.__main__ as launcher

        return launcher

    def shipped(self) -> dict:
        from podlibre import paths as _paths
        from podlibre.ui import theme as theming

        return theming.discover(_paths.THEMES)

    def settings(self) -> MainWindow:
        """The real Settings page, wired by the launcher.

        The font, the sheet, the theme and the language belong to the
        process, so they are put back: a test that leaves the application in
        Italian leaves every test after it reading Italian, and one that
        leaves it dark leaves the next one unable to tell a theme change from
        no change at all.
        """
        from PySide6.QtGui import QFont
        from podlibre.ui import theme as theming

        was = QFont(self.app.font()), self.app.styleSheet()
        self.addCleanup(self.app.setStyleSheet, was[1])
        self.addCleanup(self.app.setFont, was[0])
        self.addCleanup(i18n.set_language, LOCALES, "en")
        self.addCleanup(theming.use, theming.in_force())
        window = self.window()
        self.launcher().add_settings(self.app, window, self.shipped(), "light")
        return window

    def button(self, window, text: str):
        found, = [b for b in window.settings_page.findChildren(QPushButton)
                  if b.text() == text]
        return found

    def test_choosing_a_theme_is_remembered(self):
        from podlibre.ui.recents import THEME

        window = self.settings()
        self.button(window, self.shipped()["dark"].name).click()
        self.assertEqual(QSettings().value(THEME), "dark")
        self.assertEqual(self.launcher().chosen_theme(self.shipped()), "dark")

    def test_nothing_chosen_is_the_light_one(self):
        self.assertEqual(self.launcher().chosen_theme(self.shipped()), "")
        self.assertEqual(self.launcher().default_theme(self.shipped()),
                         "light")

    def test_a_theme_that_is_no_longer_there_is_not_drawn(self):
        """A theme is a file in a folder the user can edit, and a window with
        no stylesheet at all is not the answer to one being deleted."""
        from podlibre.ui.recents import THEME

        QSettings().setValue(THEME, "solarized")
        self.assertEqual(self.launcher().chosen_theme(self.shipped()), "")

    def test_choosing_a_language_is_remembered(self):
        from podlibre.ui.recents import LANGUAGE

        window = self.settings()
        self.button(window, i18n.LANGUAGES["fr"]).click()
        self.assertEqual(QSettings().value(LANGUAGE), "fr")
        self.assertEqual(self.launcher().chosen_language(), "fr")

    def test_a_language_podlibre_does_not_ship_is_not_set(self):
        from podlibre.ui.recents import LANGUAGE

        QSettings().setValue(LANGUAGE, "br")
        self.assertEqual(self.launcher().chosen_language(), "")

    def test_the_page_opens_on_the_language_in_force(self):
        """It was built with English marked whatever Podlibre was speaking,
        so a window in French showed English as the chosen one."""
        window = self.window()
        window.language = "it"
        self.addCleanup(i18n.set_language, LOCALES, "en")
        self.launcher().add_settings(self.app, window, self.shipped(),
                                    "light")
        self.assertTrue(self.button(window, i18n.LANGUAGES["it"]).isChecked())


class TestResettingEverySetting(WindowTestCase):
    """One button for a first run again.

    Worth testing at this depth because the preferences live in two files --
    Qt's own for what the window remembers, `settings.json` for the plugins --
    and because a reset that clears a file while the window goes on drawing
    what was in it is the kind of setting people stop trusting.
    """

    def launcher(self):
        import podlibre.__main__ as launcher

        return launcher

    def page(self) -> MainWindow:
        """The real Settings page, wired by the launcher, with somewhere of
        its own for both kinds of setting.

        The font, the sheet, the theme and the language belong to the
        process, so they are put back: a test that leaves them larger leaves
        every test after it measuring a different window.
        """
        from PySide6.QtGui import QFont
        from podlibre import paths as _paths
        from podlibre.settings import Settings
        from podlibre.ui import theme as theming
        from podlibre.ui.recents import Recents

        was = QFont(self.app.font()), self.app.styleSheet()
        self.addCleanup(self.app.setStyleSheet, was[1])
        self.addCleanup(self.app.setFont, was[0])
        self.addCleanup(i18n.set_language, LOCALES, "en")
        self.addCleanup(theming.use, theming.in_force())
        window = self.window()
        window.settings = Settings(os.path.join(self.tmp, "settings.json"))
        window.recents = Recents(QSettings())
        self.launcher().add_settings(self.app, window,
                                    theming.discover(_paths.THEMES), "light")
        return window

    def button(self, window, key: str):
        return self.named(window, i18n.t(key))

    def named(self, window, text: str):
        found, = [b for b in window.settings_page.findChildren(QPushButton)
                  if b.text() == text]
        return found

    def used(self, window) -> None:
        """Podlibre as somebody has been using it: a setting of every kind.

        Nothing switched off, because switching a plugin back on means
        loading it: that half is tested where the loader is, in
        `tests/test_plugin.py`.
        """
        from podlibre import paths as _paths
        from podlibre.ui import theme as theming

        self.button(window, "prefs.text_large").click()
        self.button(window, "prefs.start_last").click()
        self.named(window, theming.discover(_paths.THEMES)["dark"].name).click()
        self.named(window, i18n.LANGUAGES["fr"]).click()
        window.toggle_sidebar()
        window.recents.pin("/somewhere/ondes")
        window.settings.plugin("rss_import").set("key", "secret")

    def answer(self, window, said: str):
        """Press Reset, and press *said* on the question that follows.

        By what the button says rather than by a standard button: there are
        three answers now, and the one in the middle is a button of this
        page's own. The box is kept, so a test can read what it offered.
        """
        from PySide6.QtWidgets import QMessageBox

        seen = []

        def shown(box):
            seen.append(box)
            for button in box.buttons():
                if button.text().replace("&", "") == said:
                    button.click()
                    return 0
            raise AssertionError(
                f"no button says {said!r}: "
                f"{[one.text() for one in box.buttons()]}")

        with mock.patch.object(QMessageBox, "exec", new=shown):
            self.button(window, "prefs.reset_button").click()
        return seen[0] if seen else None

    def yes(self, window):
        return self.answer(window, i18n.t("prefs.reset_button"))

    def no(self, window):
        return self.answer(window, i18n.t("window.cancel"))

    def quitting(self, window):
        return self.answer(window, i18n.t("prefs.reset_and_quit"))

    def test_the_settings_page_offers_it(self):
        window = self.page()
        self.assertTrue(self.button(window, "prefs.reset_button").isEnabled())
        said = [label.text() for label in
                window.settings_page.findChildren(QLabel)]
        self.assertIn(i18n.t("prefs.reset"), said)
        self.assertIn(i18n.t("prefs.reset_hint"), said)

    def test_it_asks_before_doing_anything(self):
        """And the question says what will go: "settings" on its own does
        not tell anybody that a key a plugin kept goes with them."""
        window = self.page()
        box = self.no(window)
        self.assertEqual(box.text(), i18n.t("prefs.reset_confirm"))

    def test_and_offers_three_answers_least_first(self):
        """Change nothing, forget it and carry on, forget it and leave --
        left to right, so the pointer reaches the harmless one first. Qt
        lays buttons out by what they mean rather than by the order they
        are added, which put the two that cannot be undone first."""
        window = self.page()
        box = self.no(window)
        laid = sorted(box.buttons(),
                      key=lambda one: one.mapTo(box, one.rect().topLeft()).x())
        self.assertEqual([one.text().replace("&", "") for one in laid],
                         [i18n.t("window.cancel"),
                          i18n.t("prefs.reset_button"),
                          i18n.t("prefs.reset_and_quit")])

    def test_and_both_keys_that_mean_no_say_no(self):
        """Return and Escape: a button in this role is neither by itself."""
        window = self.page()
        box = self.no(window)
        cancel, = [one for one in box.buttons()
                   if one.text().replace("&", "") == i18n.t("window.cancel")]
        self.assertIs(box.defaultButton(), cancel)
        self.assertIs(box.escapeButton(), cancel)

    def test_reset_and_quit_forgets_everything_and_leaves(self):
        from PySide6.QtWidgets import QApplication

        window = self.page()
        self.used(window)
        with mock.patch.object(QApplication, "quit") as left:
            self.quitting(window)
        self.assertTrue(left.called)
        self.assertIsNone(window.settings.plugin("rss_import").get("key"))

    def test_and_does_not_write_down_how_large_the_window_was(self):
        """Which is the point of it: the next launch is a first run in
        every way, and a first run opens at the size Podlibre asks for.

        The window is closed afterwards because that is what happens on the
        way out, and a close is what writes the size down: leaving by this
        button used to put the one thing back that the reset was for.
        """
        from PySide6.QtCore import QSettings as Kept
        from PySide6.QtWidgets import QApplication

        from podlibre.ui.recents import GEOMETRY

        window = self.page()
        window.resize(640, 480)
        with mock.patch.object(QApplication, "quit"):
            self.quitting(window)
        window.close()
        self.assertIsNone(Kept().value(GEOMETRY))

    def test_but_a_window_that_stays_goes_on_remembering(self):
        """Forgetting is what the reset did, not what it leaves the window
        doing: somebody who drags it wider afterwards means it."""
        from PySide6.QtCore import QSettings as Kept

        from podlibre.ui.recents import GEOMETRY

        window = self.page()
        self.yes(window)
        window.resize(640, 480)
        window.close()
        self.assertTrue(Kept().value(GEOMETRY))

    def test_a_plain_reset_stays_where_it_is(self):
        from PySide6.QtWidgets import QApplication

        window = self.page()
        with mock.patch.object(QApplication, "quit") as left:
            self.yes(window)
        self.assertFalse(left.called)

    def test_and_lands_on_the_home_page(self):
        """Where a first run lands, and where the reset has just said
        Podlibre opens. Not remembered: a page somebody is on by way of a
        reset is not a page they chose."""
        from podlibre.ui.recents import LAST_PAGE

        window = self.page()
        window.show_page("shows")
        self.yes(window)
        self.assertEqual(window.current_page(), "home")
        self.assertIsNone(QSettings().value(LAST_PAGE))

    def test_and_puts_the_window_back_to_the_size_a_first_run_opens_at(self):
        window = self.page()
        window.resize(640, 480)
        self.yes(window)
        screen = QApplication.primaryScreen()
        wanted = min(MainWindow.WANTED[0], screen.availableGeometry().width())
        self.assertEqual(window.size().width(), wanted)

    def test_and_takes_no_for_an_answer(self):
        from podlibre.ui.recents import TEXT_SIZE

        window = self.page()
        self.used(window)
        self.no(window)
        self.assertEqual(QSettings().value(TEXT_SIZE), "large")
        self.assertTrue(window.recents.is_pinned("/somewhere/ondes"))
        self.assertEqual(window.settings.plugin("rss_import").get("key"),
                         "secret")

    def test_yes_forgets_what_the_window_remembers(self):
        from podlibre.ui.recents import LANGUAGE, OPEN_ON, TEXT_SIZE, THEME

        window = self.page()
        self.used(window)
        self.yes(window)
        self.assertIsNone(QSettings().value(TEXT_SIZE))
        self.assertIsNone(QSettings().value(OPEN_ON))
        self.assertIsNone(QSettings().value(THEME))
        self.assertIsNone(QSettings().value(LANGUAGE))
        self.assertIsNone(QSettings().value("ui/sidebar"))
        self.assertEqual(self.launcher().text_size(), "normal")
        self.assertEqual(self.launcher().where_to_open(), "home")

    def test_and_draws_the_theme_and_the_language_it_starts_with(self):
        """Forgetting the theme and leaving the window dark is a file that
        disagrees with the screen."""
        from podlibre.ui import theme as theming

        window = self.page()
        self.used(window)
        self.yes(window)
        self.assertEqual(theming.in_force().id, "light")
        self.assertEqual(window.language, "en")
        self.assertEqual(i18n.t("prefs.title"), "Appearance and language")

    def test_and_what_the_plugins_keep(self):
        """A plugin's own section is in that file too, which is why the
        question says so: an address or a key goes with the rest."""
        window = self.page()
        self.used(window)
        self.yes(window)
        self.assertIsNone(window.settings.plugin("rss_import").get("key"))

    def test_and_the_home_page(self):
        window = self.page()
        self.used(window)
        self.yes(window)
        self.assertFalse(window.recents.is_pinned("/somewhere/ondes"))
        self.assertIsNone(QSettings().value("home/recents"))

    def test_the_interface_is_drawn_at_the_default_size_again(self):
        """Forgetting the size and leaving the window large is a file that
        disagrees with the screen."""
        window = self.page()
        self.used(window)
        self.assertEqual(self.app.font().pointSizeF(), 12.0)
        self.yes(window)
        self.assertEqual(self.app.font().pointSizeF(), 10.0)
        self.assertIn("font-size: 17.0pt", self.app.styleSheet())

    def test_and_this_screen_shows_the_defaults_as_chosen(self):
        window = self.page()
        self.used(window)
        self.yes(window)
        self.assertTrue(self.button(window, "prefs.text_normal").isChecked())
        self.assertTrue(self.button(window, "prefs.start_home").isChecked())

    def test_and_the_sidebar_comes_back(self):
        window = self.page()
        self.used(window)
        self.yes(window)
        self.assertEqual(window.sidebars.maximumWidth(),
                         MainWindow.SIDEBAR_WIDTH)
        self.assertTrue(window.header.sidebar_button.isChecked())

    def test_the_home_page_has_no_podcasts_left_on_it(self):
        """The library is the list of where podcasts are, and a first run has
        none: forgetting the home page's order while keeping the podcasts it
        is an order of would be half a reset."""
        window = self.page()
        self.library.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.yes(window)
        self.assertEqual(self.library.all(), [])
        self.assertEqual(window.home_page.shows_from(), [])

    def test_but_not_one_file_of_theirs(self):
        """Removing is not deleting. The folder, the show file and every
        recording in it are exactly where they were."""
        window = self.page()
        folder = os.path.join(self.tmp, "Ondes")
        self.library.create(folder, "Ondes")
        self.yes(window)
        self.assertIsNotNone(Show.find_file(folder))


class TestTheWorkflowMenu(WindowTestCase):
    """The far end of the strip says which workflow this podcast is being
    made with, and offers the others.

    It was a pencil that opened the editor and nothing else -- so which
    workflow was in use was written nowhere on the screen, and changing it
    meant going to the editor to find out there was a choice.
    """

    def bar(self, chosen: str = "quick"):
        window = self.window()
        window.top_bar.offer_workflows(
            [("full", "Full"), ("quick", "Quick")], chosen, W.SCOPE_EPISODE)
        return window

    def menu(self, window):
        menu = window.top_bar.workflow_menu()
        self.addCleanup(menu.deleteLater)
        return menu

    def said(self, menu) -> list:
        return [action.text() for action in menu.actions()
                if not action.isSeparator()]

    def test_the_button_says_which_one_is_in_use(self):
        self.assertEqual(self.bar().top_bar._edit.text(), "Quick")

    def test_editing_this_one_comes_first(self):
        """Which is what the button used to do, and is still the thing
        somebody who opens the menu is most likely to want."""
        self.assertEqual(self.said(self.menu(self.bar()))[0],
                         i18n.t("menu.edit_workflow"))

    def test_then_every_workflow_there_is(self):
        self.assertEqual(self.said(self.menu(self.bar()))[1:],
                         ["Full", "Quick"])

    def test_and_the_one_in_use_is_ticked(self):
        menu = self.menu(self.bar())
        ticked = [action.text() for action in menu.actions()
                  if action.isCheckable() and action.isChecked()]
        self.assertEqual(ticked, ["Quick"])

    def test_choosing_another_says_which(self):
        window = self.bar()
        asked = []
        window.top_bar.workflow_chosen.connect(
            lambda scope, which: asked.append((scope, which)))
        full, = [action for action in self.menu(window).actions()
                 if action.text() == "Full"]
        full.trigger()
        self.assertEqual(asked, [(W.SCOPE_EPISODE, "full")])

    def test_a_long_name_does_not_push_the_strip_about(self):
        """A plugin may call its workflow anything at all, and the strip is
        not the place to read it."""
        window = self.window()
        window.top_bar.offer_workflows(
            [("mine", "A workflow with a really quite long name")], "mine",
            W.SCOPE_EPISODE)
        said = window.top_bar._edit.text()
        self.assertNotEqual(said, "A workflow with a really quite long name")
        self.assertTrue(said.endswith("\u2026"), said)

    def test_choosing_one_changes_how_the_podcast_is_made(self):
        """End to end: the choice is kept in the show file, which is what
        draws the strip."""
        import podlibre.__main__ as launcher

        window = self.window()
        show = Show.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.addCleanup(show.close)
        window.current_show = show
        self.assertEqual(show.workflow().id, "full")
        launcher.choose_workflow(window, W.SCOPE_EPISODE, "quick")
        self.assertEqual(show.workflow().id, "quick")

    def test_and_the_strip_is_drawn_again_at_the_level_on_screen(self):
        """No episode is open here, so what the strip is drawing is the
        podcast's own workflow -- and that is what the button names, whatever
        was just chosen for the episodes."""
        import podlibre.__main__ as launcher

        window = self.window()
        show = Show.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.addCleanup(show.close)
        window.current_show = show
        launcher.choose_workflow(window, W.SCOPE_EPISODE, "quick")
        self.assertEqual(window.top_bar._edit.text(), "Show")


class TestTheTwoFunctionKeys(WindowTestCase):
    """F11 and F12, which every application on this desktop answers to."""

    def test_f11_fills_the_screen_and_gives_it_back(self):
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        window.toggle_fullscreen()
        QApplication.processEvents()
        self.assertTrue(window.isFullScreen())
        window.toggle_fullscreen()
        QApplication.processEvents()
        self.assertFalse(window.isFullScreen())

    def test_and_the_corners_are_square_while_it_does(self):
        """There is no desktop in the corner of a full-screen window."""
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        window.toggle_fullscreen()
        QApplication.processEvents()
        self.assertTrue(window.centralWidget().mask().isEmpty())

    def test_f12_pulls_the_drawer_open_and_shut(self):
        window = self.window()
        window.toggle_panel()
        self.assertEqual(window.panel.current(), "tasks",
                         "nothing opened on the first tab")
        window.toggle_panel()
        self.assertEqual(window.panel.current(), "")

    def test_and_puts_it_back_on_the_tab_it_was_on(self):
        window = self.window()
        window.open_panel("errors")
        window.toggle_panel()
        window.toggle_panel()
        self.assertEqual(window.panel.current(), "errors")

    def test_both_are_commands_too(self):
        """Everything Podlibre does is a command; a keystroke is one more
        way to reach one, not a thing of its own."""
        import podlibre.__main__ as launcher

        window = self.window()
        launcher.build_registry(window)
        keys = {command.id: command.shortcut
                for command in window.registry.all()}
        self.assertEqual(keys.get("view.fullscreen"), "F11")
        self.assertEqual(keys.get("view.panel"), "F12")


class TestWhatTheHomePageKeeps(WindowTestCase):
    """Pinning, taking off and opening, through the wiring that joins them.

    The page itself only says what was pressed; what that means -- and what
    is drawn next time -- is the launcher's, so this is the end of it.
    """

    def named(self, window) -> list:
        """What the cards on the page say they are, in the order drawn."""
        return [self.lines(card)[0] for card in self.cards(window)]

    def cross(self, window, name: str):
        return self.pin_and_cross(self.card_named(window, name))[1]

    def pin(self, window, name: str):
        return self.pin_and_cross(self.card_named(window, name))[0]

    def a_library(self, *names) -> None:
        for name in names:
            self.library.create(os.path.join(self.tmp, name), name)

    def home(self):
        """A window wired the way the launcher wires one."""
        import podlibre.__main__ as launcher
        from podlibre.ui.recents import Recents
        from podlibre.ui.screens import HomeScreen

        window = self.window()
        window.recents = Recents()
        window.home_page.shows_from = lambda: window.recents.choose(
            self.library.all(), lambda entry: entry.path, HomeScreen.RECENT)
        # Wired as the launcher wires it, cards and all: a card is where a
        # pin learns that it is one.
        window.home_page.contents_from = (
            lambda entries: launcher.home_contents(window, entries))
        launcher.wire_the_home_page(window)
        window.refresh_sidebar()
        return window

    def test_a_card_leaves_out_the_steps_nothing_can_serve(self):
        """Where a card and the strip part company. The strip is a map and
        draws them faded; a card is a glance at one podcast, and marks for
        work this build cannot do at all answer nothing it is asked.

        Nothing is installed here, so most of an episode's workflow has
        nobody to do it.
        """
        from podlibre.show import Show

        path = os.path.join(self.tmp, "Ondes")
        self.library.create(path, "Ondes")
        show = Show.open(path)
        show.add_episode("Pilot")
        show.close()
        window = self.home()
        # The episode's own card: the podcast's carries the same marks, and
        # its name is on both.
        marks = self.marks(self.card_named(window, "Pilot"))
        self.assertTrue(marks, "nothing drawn at all: the test proves nothing")
        self.assertLess(len(marks), len(W.FULL_EPISODE.activity_ids),
                        "every step was drawn, plugin or no plugin")
        for mark in marks:
            self.assertNotIn(i18n.t("workflow.needs_plugin"), mark.toolTip())

    def test_the_cross_takes_a_podcast_off_the_page(self):
        """Off the page, not out of the library: the sidebar still has it,
        and so does the folder it lives in."""
        self.a_library("Ondes", "Micros")
        window = self.home()
        self.cross(window, "Ondes").click()
        self.assertEqual(self.named(window), ["Micros"])
        self.assertIn("Ondes", self.sidebar_labels(window))

    def test_and_opening_it_puts_it_back(self):
        import podlibre.__main__ as launcher

        self.a_library("Ondes", "Micros")
        window = self.home()
        self.cross(window, "Ondes").click()
        launcher.open_show(window, os.path.join(self.tmp, "Ondes"))
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        self.assertIn("Ondes", self.named(window))

    def test_a_pinned_podcast_is_drawn_first(self):
        self.a_library("Ondes", "Micros", "Nuit")
        window = self.home()
        self.pin(window, "Nuit").click()
        self.assertEqual(self.named(window)[0], "Nuit")
        self.assertTrue(window.recents.is_pinned(
            os.path.join(self.tmp, "Nuit")))

    def test_and_pinning_it_again_lets_it_go(self):
        self.a_library("Ondes", "Nuit")
        window = self.home()
        self.pin(window, "Nuit").click()
        self.pin(window, "Nuit").click()
        self.assertEqual(self.named(window), ["Ondes", "Nuit"])

    def counting_glances(self):
        """Every path `Show.glance` is asked about while this is in force."""
        from podlibre.show import Show

        asked = []
        real = Show.glance.__func__

        def counted(cls, path):
            asked.append(path)
            return real(cls, path)

        Show.glance = classmethod(counted)
        self.addCleanup(setattr, Show, "glance", classmethod(real))
        return asked

    def test_one_drawing_reads_each_podcast_once(self):
        """The cards and the episodes under them come out of one walk of
        the show files. It used to be two walks, so every podcast was
        glanced twice and opened twice to draw one page."""
        self.a_library("Ondes", "Micros")
        window = self.home()
        asked = self.counting_glances()
        window.home_page.freshen()
        self.assertEqual(sorted(asked), sorted(set(asked)))
        self.assertEqual(len(asked), 2)

    def test_wiring_the_page_up_counts_as_a_change(self):
        """The hooks are set after the window is built, so the page has
        already drawn itself out of nothing by the time it has them."""
        from podlibre.ui.screens import HomeCard

        self.a_library("Ondes")
        window = self.home()
        window.show_page("home")
        window.home_page.contents_from = (
            lambda entries: ([HomeCard(description="Half an hour.")]
                             * len(entries), ()))
        window.home_page.catch_up()         # what showEvent does
        self.assertIn("Half an hour.",
                      self.lines(self.card_named(window, "Ondes")))

    def test_and_reads_nothing_while_another_page_is_on_screen(self):
        """Opening a podcast changes the library, and that used to redraw
        this page -- six show files read -- on the way to a screen that is
        not this one."""
        self.a_library("Ondes")
        window = self.home()
        window.show_page("shows")
        asked = self.counting_glances()
        window.refresh_sidebar()
        self.assertEqual(asked, [], "it read the library it was not showing")
        window.show_page("home")
        self.assertTrue(asked, "it never caught up")

    def test_what_was_opened_last_is_drawn_first(self):
        import podlibre.__main__ as launcher

        self.a_library("Ondes", "Micros")
        window = self.home()
        launcher.open_show(window, os.path.join(self.tmp, "Micros"))
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        self.assertEqual(self.named(window)[0], "Micros")


class TestTheLauncherGathersTheEpisodes(WindowTestCase):
    """What the home page is handed: the recently worked on episodes of
    every podcast in the library, newest first."""

    def a_show(self, name: str, episodes: dict):
        """A podcast with episodes, each stamped with when it was touched.

        Written into the file, because the clock has a second's resolution
        and a test that made three episodes in one second would be asking
        about an order nothing had recorded.
        """
        show = Show.create(os.path.join(self.tmp, name), name)
        self.addCleanup(show.close)
        self.library.add(os.path.join(self.tmp, name), name)
        for title, when in episodes.items():
            episode = show.add_episode(title)
            with show._write() as db:
                db.execute("UPDATE episode SET updated_at = ? WHERE id = ?",
                           (when, episode.id))
        show.close()

    def gathered(self, window):
        import podlibre.__main__ as launcher

        _cards, episodes = launcher.home_contents(window,
                                                  window.library.all())
        return list(episodes)

    def test_the_newest_come_first_whichever_podcast_they_are_in(self):
        self.a_show("Ondes", {"Older": "2026-01-01T09:00:00+00:00",
                              "Newest": "2026-03-01T09:00:00+00:00"})
        self.a_show("Micros", {"Middle": "2026-02-01T09:00:00+00:00"})
        window = self.window()
        self.assertEqual([one.title for one in self.gathered(window)],
                         ["Newest", "Middle", "Older"])

    def test_each_one_says_which_podcast_it_is_in(self):
        self.a_show("Ondes", {"Pilot": "2026-01-01T09:00:00+00:00"})
        window = self.window()
        said, = self.gathered(window)
        self.assertEqual(said.show, "Ondes")
        self.assertEqual(said.path, os.path.join(self.tmp, "Ondes"))
        self.assertTrue(said.episode_id)

    def test_a_library_of_podcasts_with_no_episodes_gathers_nothing(self):
        self.a_show("Ondes", {})
        self.assertEqual(self.gathered(self.window()), [])

    def test_and_pressing_one_opens_the_podcast_at_that_episode(self):
        import podlibre.__main__ as launcher

        self.a_show("Ondes", {"Pilot": "2026-01-01T09:00:00+00:00",
                              "Second": "2026-02-01T09:00:00+00:00"})
        window = self.window()
        wanted, = [one for one in self.gathered(window)
                   if one.title == "Pilot"]
        launcher.open_show_at(window, wanted.path, wanted.episode_id)
        self.addCleanup(lambda: window.current_show
                        and window.current_show.close())
        self.assertEqual(window.current_episode, wanted.episode_id)


class TestAskingThePrompt(WindowTestCase):
    """The field is a command line and a question box at once.

    Podlibre ships nothing that can answer -- the models arrive with the
    milestone that funds them -- so what matters here is that the offer is
    honest: it is there when something can answer, and says what would make
    it work when nothing can.
    """

    def rows(self, window) -> list:
        results = window.palette.results
        return [results.item(n).text() for n in range(results.count())]

    def test_with_nothing_to_answer_it_says_what_would(self):
        """A feature nobody can find is a feature nobody enables."""
        window = self.window()
        self.typed(window, "why is the audio quiet")
        self.assertIn(i18n.t("prompt.nothing_answers"), self.rows(window))

    def test_with_something_to_answer_it_offers_to_ask(self):
        window = self.window()
        window.ask_the_assistant = lambda question: "Because it is."
        self.typed(window, "why is the audio quiet")
        self.assertIn(i18n.t("prompt.ask", question="why is the audio quiet"),
                      self.rows(window))

    def test_an_empty_field_is_not_a_question(self):
        window = self.window()
        window.ask_the_assistant = lambda question: "Because it is."
        window.open_palette()
        self.assertNotIn(i18n.t("prompt.nothing_answers"), self.rows(window))
        for row in self.rows(window):
            self.assertFalse(row.startswith(i18n.t("prompt.ask", question="")))

    def test_asking_puts_the_answer_under_the_field(self):
        """On the thread that draws, whichever one it was answered on."""
        window = self.window()
        window.ask_the_assistant = lambda question: f"{question}: it depends."
        self.typed(window, "how long")
        QTest.keyClick(window.header.prompt, Qt.Key.Key_Down)
        QTest.keyClick(window.header.prompt, Qt.Key.Key_Return)
        for _ in range(200):
            QApplication.processEvents()
            if "how long: it depends." in self.rows(window):
                break
            time.sleep(0.01)
        self.assertIn("how long: it depends.", self.rows(window))

    def test_and_a_plugin_that_says_nothing_is_said_so(self):
        window = self.window()
        window.ask_the_assistant = lambda question: None
        window.ask("how long")
        for _ in range(200):
            QApplication.processEvents()
            if i18n.t("prompt.no_answer") in self.rows(window):
                break
            time.sleep(0.01)
        self.assertIn(i18n.t("prompt.no_answer"), self.rows(window))

    def test_asking_is_a_task_like_any_other_slow_thing(self):
        """A model on this machine takes seconds; a window that stops for
        them looks broken, and work that is not a task cannot be seen."""
        window = self.window()
        window.ask_the_assistant = lambda question: "soon"
        window.ask("how long")
        said = [task.title for task in self.tasks.all()]
        self.assertIn(i18n.t("prompt.asking"), said)
        for _ in range(200):
            QApplication.processEvents()
            if not self.tasks.running():
                break
            time.sleep(0.01)


class TestTheWayThroughThePages(WindowTestCase):
    """Back, forward and home, as every browser has them.

    Forward is new: going back used to be a one-way trip, so a step opened
    by mistake cost the way back to where you had been.
    """

    def test_forward_is_off_until_you_have_been_back(self):
        window = self.window()
        window.open_settings("nav.plugins")
        self.assertFalse(window.header.forward_button.isEnabled())

    def test_going_back_offers_the_way_forward(self):
        window = self.window()
        window.open_settings("nav.plugins")
        window.go_back()
        self.assertTrue(window.header.forward_button.isEnabled())
        window.go_forward()
        self.assertEqual(window.current_page(), "settings")

    def test_and_forward_is_spent_once_it_is_used(self):
        window = self.window()
        window.open_settings("nav.plugins")
        window.go_back()
        window.go_forward()
        self.assertFalse(window.header.forward_button.isEnabled())

    def test_going_somewhere_new_abandons_the_way_forward(self):
        """As in every browser: the pages ahead of you are the ones you
        walked back through, and this is not one of them."""
        window = self.window()
        window.open_settings("nav.plugins")
        window.go_back()
        window.show_page("shows")
        self.assertFalse(window.header.forward_button.isEnabled())

    def test_a_page_that_has_gone_is_stepped_over(self):
        """A plugin's screen goes when its plugin stops."""
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_page("mine")
        window.go_back()
        window.drop_page("mine")
        window.go_forward()
        self.assertNotEqual(window.current_page(), "mine")
        self.assertFalse(window.header.forward_button.isEnabled())

    def test_home_goes_to_the_front(self):
        window = self.window()
        window.open_settings("nav.plugins")
        window.header.home_button.click()
        self.assertEqual(window.current_page(), "home")

    def test_the_cog_opens_settings(self):
        window = self.window()
        window.header.settings_button.click()
        self.assertEqual(window.current_page(), "settings")


class TestTheSidebarSaysWhereYouAre(WindowTestCase):
    """The highlight was set only by a click here and wiped by every rebuild,
    so it was usually showing nothing or the wrong thing."""

    def checked(self, window):
        return [b.text() for b in window.sidebar._buttons if b.isChecked()]

    def test_going_to_a_page_highlights_it(self):
        window = self.window()
        window.show_page("shows")
        self.assertEqual(self.checked(window), ["All shows"])

    def test_going_somewhere_else_moves_the_highlight(self):
        window = self.window()
        window.show_page("shows")
        window.show_page("home")
        self.assertEqual(self.checked(window), [])

    def test_it_survives_the_sidebar_being_rebuilt(self):
        window = self.window()
        window.show_page("shows")
        window.refresh_sidebar()
        self.assertEqual(self.checked(window), ["All shows"])

    def test_the_drawer_leaves_it_where_it_is(self):
        """Opening a tab is not leaving the page you are on, and moving the
        highlight off it said you had."""
        window = self.window()
        window.show_page("shows")
        window.open_panel("tasks")
        self.assertEqual(self.checked(window), ["All shows"])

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
        window.show_page("shows")
        window._sidebar_chosen("show", None)
        self.assertEqual(window.current_page(), "shows")


class TestWhatTheMenuButtonHeld(WindowTestCase):
    """The hamburger is back, and everything on it is in the palette too.

    It was taken away once and the two things that lived only on it -- About,
    and editing the workflow -- went with it. They are commands now, which is
    why the menu can be built from what the window can do rather than being
    the only way to reach any of it.
    """

    def commands(self):
        """The shell's own commands, which the launcher registers."""
        import podlibre.__main__ as launcher

        window = self.window()
        launcher.build_registry(window)
        return window, {c.id: c for c in window.registry.all()}

    def test_the_header_has_one(self):
        window = self.window()
        self.assertTrue(window.header.menu_button.isEnabled())

    def test_it_holds_what_has_no_button_of_its_own(self):
        """Built when it is asked for, so it says what is true now."""
        window = self.window()
        menu = self.menu_of(window)
        said = [action.text() for action in menu.actions()]
        for key in ("menu.edit_workflow", "nav.log", "menu.about",
                    "command.quit"):
            self.assertIn(i18n.t(key), said, key)

    def test_and_nothing_that_has_one(self):
        """Settings is the cog beside it, and Plugins is a section of that.
        A thing in two places is two things to keep in step."""
        window = self.window()
        said = [action.text() for action in self.menu_of(window).actions()]
        self.assertNotIn(i18n.t("nav.settings"), said)
        self.assertNotIn(i18n.t("nav.plugins"), said)

    def menu_of(self, window):
        """What the hamburger would drop. Asking the window for it rather
        than clicking the button: a menu that opens waits for a click."""
        menu = window.menu()
        self.addCleanup(menu.deleteLater)
        return menu

    def test_about_is_reachable(self):
        _window, commands = self.commands()
        self.assertIn("app.about", commands)

    def test_editing_the_workflow_is_reachable(self):
        _window, commands = self.commands()
        self.assertIn("workflow.edit", commands)

    def test_quitting_keeps_its_shortcut(self):
        _window, commands = self.commands()
        self.assertEqual(commands["app.quit"].shortcut, "Ctrl+Q")

    def test_preferences_keeps_the_shortcut_the_menu_showed(self):
        _window, commands = self.commands()
        self.assertEqual(commands["settings.open"].shortcut, "Ctrl+,")

    def test_both_of_them_go_to_settings(self):
        """Plugins is a section of it now, so the command opens the page on
        that section rather than going somewhere of its own."""
        window, commands = self.commands()
        for command_id in ("plugins.open", "settings.open"):
            window.show_page("shows")
            commands[command_id].run()
            self.assertEqual(window.current_page(), "settings", command_id)
            self.assertEqual(window.panel.current(), "", command_id)
        self.assertIs(window.settings_page.stack.currentWidget(),
                      window.plugins_page)

    def test_and_the_log_opens_the_drawer(self):
        window, commands = self.commands()
        commands["log.open"].run()
        self.assertEqual(window.panel.current(), "log")

    def test_editing_the_workflow_says_so_with_no_episode_open(self):
        """It used to be a disabled menu entry; now it says why."""
        window, commands = self.commands()
        commands["workflow.edit"].run()
        self.assertTrue(window.status.text())


class TestEveryMenuIsOneOfPodlibresOwn(WindowTestCase):
    """The hamburger, the history, the workflow's list, and the one the
    sidebar offers instead of a button nobody with a keyboard can reach.

    All four are rounded by the stylesheet, and a menu that paints its own
    ground fills those corners straight back in -- so the ground has to stop
    where the border does, the way the window's own corners do.
    """

    def corner(self, menu) -> int:
        """What the menu paints in its top left corner, as alpha.

        Under a shipped sheet, since that is what rounds the corner: a cut
        one needs the two to agree. On the menu rather than on the
        application, which would re-resolve every widget in the process.
        """
        from podlibre import paths
        from podlibre.ui import theme as theming

        menu.setStyleSheet(theming.stylesheet(
            theming.discover(paths.THEMES)["light"]))
        menu.popup(QPoint(0, 0))
        self.addCleanup(menu.hide)
        for _ in range(3):
            self.app.processEvents()
        return menu.grab().toImage().pixelColor(0, 0).alpha()

    def test_the_hamburger_is_cut_at_the_corners(self):
        self.assertEqual(self.corner(self.window().menu()), 0)

    def test_and_the_history(self):
        window = self.window()
        for key in ("shows", "settings", "home"):
            window.show_page(key)
        self.assertEqual(self.corner(window.history_menu()), 0)

    def test_and_the_workflows_own_list(self):
        window = self.window()
        window.top_bar.offer_workflows([("full", "Full episode")], "full",
                                       scope="episode")
        self.assertEqual(self.corner(window.top_bar.workflow_menu()), 0)

    def test_and_the_one_the_sidebar_offers(self):
        """Opened with `exec`, which in a test waits for a click that never
        comes, so the menu is caught on its way to the screen."""
        from podlibre.ui import window as shell

        window = self.window()
        path = os.path.join(self.tmp, "Ondes Courtes")
        self.library.create(path, "Ondes Courtes")
        window.refresh_sidebar()
        button = [b for b in window.sidebar.findChildren(QPushButton)
                  if b.property("page_key")][0]
        caught = []
        made_here = shell._menu

        def catch(parent=None):
            menu = made_here(parent)
            # On the instance: PySide resolves `exec` in C++, where a patch
            # on the class never reaches it.
            menu.exec = lambda *where: caught.append(menu)
            return menu

        with mock.patch.object(shell, "_menu", catch):
            window.sidebar._offer_removal(button, "show", path)
        self.assertEqual(len(caught), 1, "the sidebar made its own menu")
        self.addCleanup(caught[0].deleteLater)
        self.assertEqual(self.corner(caught[0]), 0)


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

    def fill(self, in_use="full", known=None, installed=("everything",
                                                         "tagger")):
        """*installed* decides what can be added: a step nothing serves is
        drawn faded once it is in, so a new one is not offered."""
        self.editor.set_workflows(
            self.show.workflows(),
            known if known is not None else self.everything(),
            in_use, self.shipped, installed=set(installed))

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

    def test_and_only_steps_something_can_serve(self):
        """A step nothing serves is drawn faded once it is in a workflow, so
        offering a new one here is offering work this machine cannot do."""
        mine = W.Activity("tag_mood", W.SCOPE_EPISODE, "enrich",
                          provides=("tagger",))
        self.fill(in_use="quick", known=W.registry([mine]),
                  installed=("everything",))
        self.assertNotIn("tag_mood", self.offered())
        self.fill(in_use="quick", known=W.registry([mine]),
                  installed=("everything", "tagger"))
        self.assertIn("tag_mood", self.offered())

    def test_every_step_in_either_column_carries_its_mark(self):
        """The same mark it has on the workflow page, so that moving one
        between the columns is recognisably the same step."""
        self.fill(in_use="quick")
        for listing in (self.editor._in, self.editor._out):
            for n in range(listing.count()):
                item = listing.item(n)
                self.assertFalse(item.icon().isNull(),
                                 item.data(Qt.ItemDataRole.UserRole))

    def test_a_step_with_no_icon_of_its_own_carries_the_generic_one(self):
        mine = W.Activity("tag_mood", W.SCOPE_EPISODE, "enrich",
                          provides=("tagger",))
        self.fill(known=W.registry([mine]))
        row, = [self.editor._out.item(n)
                for n in range(self.editor._out.count())
                if self.editor._out.item(n).data(
                    Qt.ItemDataRole.UserRole) == "tag_mood"]
        self.assertEqual(row.data(icons.ITEM_MARK), (W.DEFAULT_ICON, "text_dim"))

    def test_a_theme_change_redraws_them(self):
        """A row is not a widget, so walking the children does not reach it --
        and a mark left in the old theme's ink is invisible in the new one."""
        self.fill()
        row = self.editor._in.item(0)
        was = row.icon().pixmap(icons.SIZE, icons.SIZE).toImage()
        from podlibre import paths as _paths
        from podlibre.ui import theme as theming
        themes = theming.discover(_paths.THEMES)
        theming.use(themes["dark"])
        self.addCleanup(theming.use, themes["light"])
        icons.repaint(self.editor)
        self.assertNotEqual(row.icon().pixmap(icons.SIZE,
                                              icons.SIZE).toImage(), was)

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

    def duplicated_as(self, name: str) -> list:
        """The ids the editor saves under when a copy is given that name."""
        saved = []
        self.editor.workflow_saved.connect(
            lambda i, n, s: saved.append(i))
        with mock.patch.object(QInputDialog, "getText",
                               return_value=(name, True)):
            self.editor._duplicate_current()
        return saved

    def test_a_copy_named_like_a_shipped_one_gets_an_id_of_its_own(self):
        """Saved under the shipped id, it was stored and never read: the
        shipped one answers to that id first."""
        self.fill()
        taken = sorted(self.shipped)[0]
        self.assertEqual(self.duplicated_as(taken), [f"{taken}-2"])

    def test_and_a_copy_named_like_one_of_yours_does_not_write_over_it(self):
        self.show.save_workflow(
            W.Workflow("mine", "Mine", activity_ids=("transcribe",)))
        self.fill()
        self.assertEqual(self.duplicated_as("Mine"), ["mine-2"])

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

    def test_one_a_plugin_offers_is_listed_and_is_not_yours_to_delete(self):
        """It arrived with a plugin and leaves with it. Delete would have
        looked enabled and done nothing, because there is nothing of the
        user's to delete."""
        mine = W.Workflow("tagger.simple", "Simple",
                          activity_ids=("transcribe",))
        self.editor.set_workflows(
            self.show.workflows(offered=[mine]), W.registry(),
            "tagger.simple", self.shipped, offered={"tagger.simple"})
        self.assertEqual(self.editor.steps(), ["transcribe"])
        self.assertFalse(self.editor._delete.isEnabled())

    def test_and_says_where_it_came_from(self):
        """"Shipped with Podlibre" would be a lie on a plugin's workflow."""
        mine = W.Workflow("tagger.simple", "Simple",
                          activity_ids=("transcribe",))
        self.editor.set_workflows(
            self.show.workflows(offered=[mine]), W.registry(),
            "full", self.shipped, offered={"tagger.simple"})
        tips = [self.editor._chooser.item(n).toolTip()
                for n in range(self.editor._chooser.count())
                if self.editor._chooser.item(n).data(
                    Qt.ItemDataRole.UserRole) == "tagger.simple"]
        self.assertEqual(tips, [i18n.t("editor.offered")])

    def test_saving_somebody_elses_workflow_makes_a_copy(self):
        """A plugin's workflow is no more the user's to write over than a
        shipped one. Delete was greyed for it and Save was not."""
        mine = W.Workflow("tagger.simple", "Simple",
                          activity_ids=("transcribe",))
        self.editor.set_workflows(
            self.show.workflows(offered=[mine]), W.registry(),
            "tagger.simple", self.shipped, offered={"tagger.simple"})
        saved = []
        self.editor.workflow_saved.connect(
            lambda wid, name, steps: saved.append(wid))
        with mock.patch.object(QInputDialog, "getText",
                               return_value=("Mine", True)):
            self.editor._save_current()
        self.assertEqual(saved, ["mine"], "it wrote over the plugin's workflow")

    def test_add_and_remove_wait_for_something_to_move(self):
        """Enabled with nothing selected, they were two buttons that did
        nothing and said nothing about why."""
        self.fill()
        self.assertFalse(self.editor._add.isEnabled())
        self.assertFalse(self.editor._remove.isEnabled())

        self.editor._in.setCurrentRow(0)
        self.assertTrue(self.editor._remove.isEnabled())
        self.assertFalse(self.editor._add.isEnabled())

    def test_and_follow_the_selection_as_it_moves(self):
        """The invariant, rather than one case of it: a button is enabled
        exactly when the list it reads has something selected."""
        self.fill(in_use="quick")
        self.editor._out.setCurrentRow(0)
        self.assertTrue(self.editor._add.isEnabled())
        self.editor._add_chosen()
        self.assertEqual(self.editor._add.isEnabled(),
                         self.editor._out.currentItem() is not None)
        self.assertEqual(self.editor._remove.isEnabled(),
                         self.editor._in.currentItem() is not None)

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


class TestEverythingFollowsTheLanguage(WindowTestCase):
    """The window retranslates whatever is in its stack.

    The list it used to walk named three screens, so Preferences and anything
    added later stayed in the old language. Walking the stack means a screen
    added afterwards cannot be forgotten.
    """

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
        self.assertIn("Alle Podcasts", labels)

    def test_and_so_do_the_headers_tooltips(self):
        """They are the only words that bar has, and they were set once at
        construction: every one of them stayed in the language Podlibre
        started in, with the keystroke beside it."""
        window = self.window()
        i18n.set_language(LOCALES, "de")
        window.retranslate()
        self.assertEqual(window.header.sidebar_button.toolTip(),
                         "Seitenleiste ein- oder ausblenden  (Ctrl+B)")
        self.assertEqual(window.header.workflow_button.toolTip(),
                         "Workflow ein- oder ausblenden  (Ctrl+Shift+B)")
        self.assertEqual(window.header.prompt.placeholderText(),
                         i18n.t("prompt.placeholder"))

    def test_and_so_do_the_drawers_tabs(self):
        """Preferences is put there from outside the window, so this one
        asks after a tab the window builds itself."""
        window = self.window()
        i18n.set_language(LOCALES, "de")
        window.retranslate()
        labels = [b.text()
                  for b in window.panel.handle.findChildren(QPushButton)]
        self.assertIn("Aufgaben", labels)

    def test_the_home_page_follows_too(self):
        """It had no `retranslate` at all, so choosing German left the
        podcasts, the episodes and the tip in German -- those are built
        again for their own reasons -- and the title, the buttons and the
        two headings in English until Podlibre was next started."""
        window = self.window(with_show=True)
        window.show_page("home")
        english = [i18n.t(key) for key in
                   ("about.blurb", "home.recent",
                    "nav.plugins", "welcome.palette")]

        i18n.set_language(LOCALES, "de")
        window.retranslate()
        said = [label.text()
                for label in window.home_page.findChildren(QLabel)]
        said += [button.text()
                 for button in window.home_page.findChildren(QPushButton)]
        for key in ("about.blurb", "home.recent",
                    "nav.plugins", "welcome.palette"):
            self.assertIn(i18n.t(key), said, key)
        for word in english:
            self.assertNotIn(word, said, word)

    def test_and_what_the_cards_say_with_it(self):
        """A card's words are written when it is built, and a language says
        nothing about the data it is built from -- so the page has to be
        told to draw rather than asked."""
        from podlibre.ui.screens import HomeCard

        window = self.window(with_show=True)
        window.home_page.contents_from = (
            lambda entries: ([HomeCard(episodes=3)] * len(entries), ()))
        window.show_page("home")
        self.assertIn(i18n.t("home.episodes", count=3),
                      self.lines(self.cards(window)[0]))

        i18n.set_language(LOCALES, "de")
        window.retranslate()
        self.assertIn(i18n.t("home.episodes", count=3),
                      self.lines(self.cards(window)[0]))

    def test_the_appearance_pane_follows(self):
        from podlibre.ui.screens import PreferencesScreen
        from podlibre.ui.theme import Theme

        window = self.window()
        screen = PreferencesScreen({"light": Theme("light", "Light", {})},
                                   {"en": "English", "fr": "Français"})
        window.settings_page.add_pane("prefs.title", screen, first=True)
        english = screen._headings[0].text()

        i18n.set_language(LOCALES, "fr")
        window.retranslate()
        self.assertNotEqual(screen._headings[0].text(), english)
        self.assertEqual(screen._headings[0].text(), i18n.t("prefs.title"))

    @unittest.skipUnless(HAVE_PLUGGY, "pluggy is not installed")
    def test_a_plugin_is_told_so_its_own_catalogue_can_follow(self):
        """A plugin keeps its own strings, so it cannot be retranslated from
        here -- it is told, and does it itself."""

        class Listening:
            def __init__(self):
                self.language = None

            @hookimpl
            def on_event(self, event_name, event_data):
                if event_name == "language_changed":
                    self.language = event_data.get("language")
                return event_data

        from podlibre import loader
        window = self.window()
        window.plugin_manager = loader.manager()
        plugin = Listening()
        window.plugin_manager.register(plugin)

        window.language = "fr"
        window.retranslate()

        self.assertEqual(plugin.language, "fr")

    def test_no_screen_shows_a_raw_key(self):
        """A key on screen is the commonest way a missing string shows up."""
        window = self.window(with_show=True)
        for code in ("en", "fr", "de", "es", "it", "nl"):
            i18n.set_language(LOCALES, code)
            window.retranslate()
            for index in range(window.stack.count()):
                for label in window.stack.widget(index).findChildren(QLabel):
                    text = label.text()
                    self.assertFalse(
                        re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", text),
                        f"{code}: a raw key is on screen: {text!r}")


def plugin_row(**over) -> dict:
    """One row of the Plugins screen, with only what a test cares about.

    The eleven keys were spelled out in full in every case, which said nothing
    about what each one was varying and meant a twelfth key would touch them all.
    """
    return {"id": "mood", "name": "Mood", "identifier": "", "author": "",
            "version": "", "date": "", "description": "", "steps": [],
            "fields": [], "uses": [], "problems": [], "enabled": True,
            "homepage": "", "needs": [], "contested": [], **over}


class TestThePluginsScreen(WindowTestCase):
    """What is loaded, and what did not load.

    The second half is why this screen earns its place: a plugin that will not
    import is reported and skipped so Podlibre still starts, which means it
    fails quietly. Without somewhere to look, the only symptom is a step that
    never appears.
    """

    def texts(self, window):
        return [label.text()
                for label in window.plugins_page.findChildren(QLabel)]

    def test_a_loaded_plugin_is_listed_with_what_it_contributes(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="rss_import", name="RSS Import",
                        steps=["Import from RSS"],
                        fields=["source_feed"])])
        texts = self.texts(window)
        self.assertIn("RSS Import", texts)
        self.assertIn("rss_import", texts)
        self.assertTrue(any("Import from RSS" in t for t in texts))
        self.assertTrue(any("source_feed" in t for t in texts))

    def test_one_that_failed_says_so_and_why(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [], [("mood/main.py", "ModuleNotFoundError: No module named 'x'")])
        texts = self.texts(window)
        self.assertIn("mood/main.py", texts)
        self.assertTrue(any("No module named" in t for t in texts))

    def test_a_failure_is_marked_as_one(self):
        window = self.window()
        window.plugins_page.set_plugins([], [("mood/main.py", "boom")])
        pills = [label.objectName()
                 for label in window.plugins_page.findChildren(QLabel)
                 if label.objectName().startswith("Pill")]
        self.assertIn("PillBlocked", pills)

    def test_a_plugin_that_only_listens_says_that_rather_than_nothing(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="quiet", name="Quiet")])
        self.assertTrue(any("listens" in t for t in self.texts(window)))

    def test_with_nothing_installed_it_says_so(self):
        window = self.window()
        window.plugins_page.set_plugins([])
        self.assertTrue(any("No plugins installed" in t
                            for t in self.texts(window)))

    def test_it_is_reachable_through_settings(self):
        window = self.window()
        window.open_settings("nav.plugins")
        self.assertIs(window.settings_page.stack.currentWidget(),
                      window.plugins_page)

    def test_it_follows_the_language(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="quiet", name="Quiet")])
        i18n.set_language(LOCALES, "fr")
        window.retranslate()
        self.assertTrue(any("écoute" in t for t in self.texts(window)))

    def test_redrawing_does_not_leave_the_old_entries_behind(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="a", name="First")])
        window.plugins_page.set_plugins(
            [plugin_row(id="b", name="Second")])
        texts = self.texts(window)
        self.assertIn("Second", texts)
        self.assertNotIn("First", texts)

    def test_switching_one_off_does_not_hide_what_it_is(self):
        """A plugin with no description is one nobody can decide about: you
        can see that something is off, but not what, nor what you would get
        back. Its class is read without loading it, so it keeps its words."""
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(identifier="com.example.mood", author="Camille",
                        version="2.1.0", date="2026-10-05",
                        description="Tags how an episode feels.",
                        steps=["Tag the mood"], fields=["mood"],
                        uses=["network"], enabled=False)])
        said = " ".join(self.texts(window))

        self.assertIn("Mood", said)
        self.assertIn("Tags how an episode feels.", said)
        self.assertIn("Tag the mood", said)
        self.assertIn("mood", said)
        self.assertIn("internet", said)               # what it says it does
        self.assertIn("Switched off", said)           # and that it is off

    def test_who_wrote_it_and_which_version(self):
        """What somebody deciding whether to keep it switched on needs."""
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(identifier="com.example.mood", author="Camille",
                        version="2.1.0", date="2026-10-05")])
        said = " ".join(self.texts(window))
        self.assertIn("com.example.mood", said)
        self.assertIn("Camille", said)
        self.assertIn("2.1.0", said)
        self.assertIn("2026-10-05", said)

    def test_a_plugin_that_says_none_of_that_is_told_so(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="anon", name="Anon",
                        problems=["no author", "no version"])])
        said = " ".join(self.texts(window))
        self.assertIn("no author", said)
        self.assertIn("no version", said)


class TestWhatAPluginSaysItDoes(WindowTestCase):
    """A claim, shown as one.

    The capability gate went when plugins moved into this process, because
    nothing it withheld could be withheld any more. What is left is a
    declaration -- useful for reading a plugin before trusting it, and
    dangerous only if it is dressed up as a guarantee.
    """

    def texts(self, window):
        return [label.text()
                for label in window.plugins_page.findChildren(QLabel)]

    def test_what_a_plugin_declares_is_shown_in_words(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="rss_import", name="RSS Import", uses=["network"])])
        self.assertTrue(any("internet" in text for text in self.texts(window)),
                        self.texts(window))

    def test_the_screen_says_it_is_not_enforced(self):
        """Without this the list reads as a permission screen, which would be
        telling the user something untrue."""
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="rss_import", name="RSS Import", uses=["network"])])
        said = " ".join(self.texts(window))
        self.assertIn("not enforced", said)
        self.assertIn("can do anything you can do", said)

    def test_a_plugin_declaring_nothing_says_that_too(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(id="quiet", name="Quiet")])
        self.assertTrue(any("only reads and writes" in text
                            for text in self.texts(window)), self.texts(window))

    def test_a_word_outside_the_vocabulary_is_not_shown(self):
        """Otherwise a plugin invents its own reassuring phrase."""
        import podlibre.__main__ as launcher
        from podlibre.loader import hookimpl

        class Inventive:
            @hookimpl
            def podlibre_uses(self):
                return ["network", "completely harmless, we promise"]

        self.assertEqual(launcher._uses_of([Inventive()]), ["network"])

    def test_the_order_is_the_vocabularys_not_the_plugins(self):
        """So two plugins' claims can be compared down a column."""
        import podlibre.__main__ as launcher
        from podlibre.loader import hookimpl

        class Backwards:
            @hookimpl
            def podlibre_uses(self):
                return ["processes", "network"]

        self.assertEqual(launcher._uses_of([Backwards()]),
                         ["network", "processes"])

    def test_a_plugin_that_raises_while_declaring_does_not_stop_the_screen(self):
        import podlibre.__main__ as launcher
        from podlibre.loader import hookimpl

        class Angry:
            @hookimpl
            def podlibre_uses(self):
                raise RuntimeError("no")

        self.assertEqual(launcher._uses_of([Angry()]), [])

    def test_a_plugin_that_declares_nothing_at_all_is_fine(self):
        import podlibre.__main__ as launcher
        self.assertEqual(launcher._uses_of([object()]), [])

    def test_every_word_in_the_vocabulary_has_words_for_a_person(self):
        from podlibre.hookspecs import USES
        for name in USES:
            self.assertNotEqual(i18n.t(f"uses.{name}"), f"uses.{name}", name)


class TestDroppingAPage(WindowTestCase):
    """Taking a page off the stack, which is what switching a plugin off does.

    The trap this guards against is a page map that quietly points at the wrong
    screens -- Preferences showing Tasks and nobody able to say why. `pages`
    holds each page's widget rather than its index on the stack, so removing
    one cannot shift the others; these say so rather than assuming it.
    """

    def pages_still_point_at_themselves(self, window):
        for name, widget in window.pages.items():
            self.assertIsNotNone(widget, name)
            self.assertGreaterEqual(window.stack.indexOf(widget), 0, name)

    def test_the_page_goes(self):
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.drop_page("mine")
        self.assertNotIn("mine", window.pages)

    def test_every_other_page_still_points_at_itself(self):
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        before = {name: widget for name, widget in window.pages.items()
                  if name != "mine"}
        window.drop_page("mine")
        self.pages_still_point_at_themselves(window)
        for name, widget in before.items():
            self.assertIs(window.pages[name], widget,
                             f"{name} now shows a different screen")

    def test_dropping_one_in_the_middle_does_not_shift_the_rest(self):
        window = self.window()
        for name in ("one", "two", "three"):
            window.mount_page(name, QLabel(name))
        window.drop_page("two")
        self.assertEqual(window.pages["three"].text(),
                         "three")

    def test_dropping_the_page_on_screen_goes_somewhere_that_exists(self):
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_page("mine")
        window.drop_page("mine")
        self.assertIn(window.current_page(), window.pages)

    def test_it_is_not_left_in_the_history(self):
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_page("mine")
        window.open_panel("errors")
        window.drop_page("mine")
        self.assertNotIn("mine", window._history)

    def test_dropping_one_that_is_not_there_is_harmless(self):
        window = self.window()
        window.drop_page("never_existed")


class TestACardDoesNotResize(WindowTestCase):
    """Switching a plugin must not change the size of its card.

    The note saying it is off is one more line, so the card grew when you
    switched it off and everything below it jumped down the screen -- under the
    pointer that had just clicked, which is how you switch off the next plugin
    by accident.
    """

    def cards(self, window):
        """The cards in the list, which are the plugins.

        Read from the list rather than from every `Card` on the screen: the
        page carries one of its own now, over the buttons that install a
        plugin, and this is about what switching one does to its own card.
        """
        return [widget for widget in widgets_in(window.plugins_page._list)
                if widget is not None and widget.objectName() == "Card"]

    def height_when(self, on: bool) -> int:
        window = self.window()
        window.plugins_page.set_plugins([plugin_row(
            identifier="com.example.mood", author="Camille", version="2.1.0",
            date="2026-10-05", description="Tags how an episode feels.",
            steps=["Tag the mood"], fields=["mood"], uses=["network"],
            enabled=on)])
        cards = self.cards(window)
        self.assertEqual(len(cards), 1)
        cards[0].resize(600, cards[0].sizeHint().height())
        return cards[0].sizeHint().height()

    def test_it_is_the_same_height_either_way(self):
        self.assertEqual(self.height_when(True), self.height_when(False))

    def test_and_it_still_says_which_it_is(self):
        window = self.window()
        window.plugins_page.set_plugins([plugin_row(enabled=False)])
        said = " ".join(label.text() for label
                        in window.plugins_page.findChildren(QLabel)
                        if label.isVisibleTo(window.plugins_page))
        self.assertIn("Switched off", said)


class TestTheMetadataStepsAreServed(WindowTestCase):
    """`show_metadata` and `metadata` are marked `shell=True`.

    Podlibre promises to serve them, and before the editors existed it served
    neither -- so the workflow showed a step that could never be done, and the
    show one could never be ticked because its completion is derived from a
    description nobody could type.
    """

    def test_the_show_step_opens_the_show_editor(self):
        window = self.window()
        window.remember_activities({})
        self.assertEqual(window.page_for("show_metadata"), "show_details")

    def test_the_episode_step_opens_the_episode_editor(self):
        window = self.window()
        window.remember_activities({})
        self.assertEqual(window.page_for("metadata"), "episode_details")

    def test_a_plugin_may_still_take_the_step_over(self):
        """A plugin declaring the same id replaces the shipped step, so what
        the shell serves is a default rather than a reservation."""
        window = self.window()
        window.remember_activities({"metadata": "fancy_metadata"})
        self.assertEqual(window.page_for("metadata"), "fancy_metadata")
        self.assertEqual(window.plugin_for("metadata"), "fancy_metadata")

    def test_and_a_page_of_the_shells_own_is_not_an_installed_plugin(self):
        """`installed_plugins` is what the workflow resolves steps against.
        Answering `episode_details` there named a page as a plugin."""
        window = self.window()
        window.remember_activities({})
        self.assertEqual(window.installed_plugins(), set())
        self.assertIsNone(window.plugin_for("metadata"))

    def test_both_editors_are_pages(self):
        window = self.window()
        self.assertIn("show_details", window.pages)
        self.assertIn("episode_details", window.pages)


class TestTheBreadcrumb(WindowTestCase):
    """Where you are, as a trail, beside the back button.

    A centred title could say only the last part, so the window read "Import
    audio" with no way to tell which episode of which podcast that was.

    One crumb per level, and no more: it is the place, not the walk. Where
    you have been is the history button's, next door.
    """

    def test_a_plain_page_is_one_crumb(self):
        window = self.window()
        window.show_page("shows")
        self.assertEqual(len(window.header.trail()), 1)

    def test_an_episode_is_the_podcast_then_the_episode(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(), show_name="Ondes")
        self.assertEqual(window.header.trail()[:3],
                         ["Ondes", i18n.t("activity.episodes.title"), "Pilot"])

    def test_opening_a_step_puts_it_on_the_end(self):
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(), show_name="Ondes")
        window.remember_activities(
            {"import_audio": "mine"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("mine",), title="Import audio")])
        window.open_activity("import_audio")
        self.assertEqual(window.header.trail()[:3],
                         ["Ondes", i18n.t("activity.episodes.title"), "Pilot"])
        self.assertEqual(window.header.trail()[-1], "Import audio")

    def test_a_step_podlibre_serves_itself_is_named_as_the_page_names_it(self):
        """The trail read "Show metadata" beside a page headed "Describe the
        show": the window knows the steps the plugins declared, and fell
        through to the id with its underscores taken out for its own."""
        window = self.podcast()
        window.open_activity("show_metadata")
        self.assertEqual(window.header.trail(),
                         ["Named", i18n.t("activity.show_metadata.title")])

    def podcast(self) -> MainWindow:
        """A window with a podcast's workflow on the strip and its name set."""
        window = self.window()
        show = Show.create(os.path.join(self.tmp, "Named"), "Named")
        self.addCleanup(show.close)
        window.top_bar.show_phases(
            W.phase_progress(W.SHOW_WORKFLOW, W.registry(),
                             W.Context(show, None), set()))
        window.name_the_show("Named")
        return window

    def test_the_trail_is_the_place_and_not_the_walk(self):
        """Opening a second step used to add a fourth crumb, and a third a
        fifth: after a morning's work the trail was a record of the morning,
        wider than the bar and saying nothing about where the page sat."""
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        window.remember_activities(
            {"import_audio": "mine", "chapters": "mine"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("mine",), title="Import audio"),
             W.Activity("chapters", W.SCOPE_EPISODE, "enrich",
                        provides=("mine",), title="Chapters")])
        window.open_activity("import_audio")
        window.open_activity("chapters")
        self.assertEqual(window.header.trail(),
                         ["Ondes", i18n.t("activity.episodes.title"),
                          "Pilot", "Chapters"])

    def test_a_step_of_the_podcasts_own_hangs_off_the_podcast(self):
        """Even with an episode open: the episode is not above the podcast's
        metadata, and a crumb saying it was would be a lie about where the
        crumb above it goes."""
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        window.open_activity("show_metadata")
        self.assertEqual(window.header.trail(),
                         ["Ondes", i18n.t("activity.show_metadata.title")])

    def test_it_is_said_in_one_line_with_chevrons_between(self):
        """What the field shows: the whole path, in the order you came down
        it. The parts were buttons, each a way back up -- but back, up and
        the sidebar are all within reach of the same hand, and the field has
        one job here, which is to say where you are."""
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes")
        self.assertEqual(window.header.prompt.text(),
                         " \u203a ".join(window.header.trail()))

    def test_what_a_bookmark_is_called(self):
        """The place, as one line: a list of episode titles said neither
        which podcast nor what you were doing when you marked it."""
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        window.remember_activities(
            {"import_audio": "mine"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("mine",), title="Import audio")])
        window.open_activity("import_audio")
        self.assertEqual(
            window.where_you_are("Episode 3"),
            f"Ondes / {i18n.t('activity.episodes.title')} / Episode 3"
            f" / Import audio")

    def test_it_names_the_episode_when_nobody_numbers_it(self):
        """Opening an episode lands on its first step, so that is the step."""
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        self.assertEqual(
            window.where_you_are(),
            f"Ondes / {i18n.t('activity.episodes.title')} / Pilot"
            f" / {i18n.t('activity.metadata.title')}")

    def test_a_step_of_the_podcasts_own_is_left_out(self):
        """A bookmark points at an episode, so naming it after work on the
        podcast would say the wrong thing about where it goes."""
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        window.open_activity("show_metadata")
        self.assertEqual(
            window.where_you_are("Episode 3"),
            f"Ondes / {i18n.t('activity.episodes.title')} / Episode 3",
            "a bookmark points at an episode, whatever page it was made on")


class TestGoingBackToThePodcastsLevel(WindowTestCase):
    """A step of the podcast closes the open episode on the way to it.

    The strip carries both levels, so the podcast's own steps are one click
    away from inside an episode. Clicking one used to leave the episode open
    underneath: the strip went on carrying its steps and the step you had
    gone back to, which is the strip saying you are in two places at once.

    There was an arrow on the strip for going up a level, and it has gone
    with this: both levels are drawn now, so the only thing above the one
    you are in is already on screen as the steps themselves.
    """

    def episode(self):
        """A real podcast with a real episode open, wired as the launcher
        wires one: what redraws the podcast's level is in the launcher."""
        from podlibre.__main__ import attach_show, draw_the_episode
        show = Show.create(os.path.join(self.tmp, "Ondes"), "Ondes")
        self.addCleanup(show.close)
        episode = show.add_episode("Pilot")
        window = self.window()
        attach_show(window, show)
        draw_the_episode(window, show, episode.id)
        return window, show, episode

    def steps(self, window) -> list:
        return [activity.id for _phase, activity in window.top_bar.steps()]

    def test_the_strip_has_both_levels_to_begin_with(self):
        window, _show, _episode = self.episode()
        self.assertIn("show_metadata", self.steps(window))
        self.assertIn("metadata", self.steps(window))

    def test_a_podcast_step_takes_the_episodes_steps_off_the_strip(self):
        window, _show, _episode = self.episode()
        window.top_bar.step_chosen.emit("show_metadata")
        # `publish_show` among them, asking for a plugin: nothing serves
        # publishing here, and the strip draws what it cannot do as well.
        self.assertEqual(self.steps(window),
                         ["show_metadata", "episodes", "publish_show"])
        self.assertEqual(window.current_page(), "show_details")

    def test_and_unselects_the_episode(self):
        window, _show, _episode = self.episode()
        window.top_bar.step_chosen.emit("show_metadata")
        self.assertIsNone(window.current_episode)

    def test_an_episode_step_leaves_the_episode_open(self):
        """The case this must not break: most of the strip is the episode's
        own work, and clicking that is not going anywhere."""
        window, _show, episode = self.episode()
        window.top_bar.step_chosen.emit("metadata")
        self.assertEqual(window.current_episode, episode.id)
        self.assertIn("metadata", self.steps(window))

    def test_and_the_plugins_hear_that_the_episode_was_left(self):
        window, _show, _episode = self.episode()
        heard = []
        window.emit_event = lambda name, data=None, **kw: heard.append(name)
        window.top_bar.step_chosen.emit("show_metadata")
        self.assertIn("episode_closed", heard)

    def test_the_strip_has_no_arrow_on_it(self):
        """Removed rather than hidden: it is the levels themselves that
        made it pointless, so there is nothing left for it to do."""
        window, _show, _episode = self.episode()
        self.assertFalse(hasattr(window.top_bar, "_up"))


class TestTheStripOnTheHomePage(WindowTestCase):
    """The home page is not inside a podcast, so the level above it is the
    application's own workflow: make a podcast, or import one.

    The strip used to go on showing the workflow of the podcast the user was
    last in -- a map of work on something nothing on the page below it named
    -- and making a podcast was a button in the page's own band, the one
    step of any workflow that was not on the strip with the others.
    """

    def home(self):
        """Wired as the launcher wires it, because what draws the strip
        there is the page opening."""
        from podlibre.__main__ import wire_the_home_page
        window = self.window()
        wire_the_home_page(window)
        window.show_page("home")
        return window

    def steps(self, window) -> list:
        return [activity.id for _phase, activity in window.top_bar.steps()]

    def test_opening_it_draws_the_applications_own_workflow(self):
        """All three, including the one a plugin serves: importing from a
        feed is drawn asking for a plugin rather than left out."""
        window = self.home()
        self.assertEqual(self.steps(window), list(W.START.activity_ids))

    def test_and_importing_joins_them_once_something_serves_it(self):
        window = self.home()
        window.remember_activities(
            {"import_show": "importer"},
            [W.Activity("import_show", W.SCOPE_APP, "start",
                        provides=("importer",))])
        window.show_page("home")
        self.assertEqual(self.steps(window), list(W.START.activity_ids))

    def test_and_it_replaces_whatever_the_strip_was_showing(self):
        """Coming home from a podcast is the case this is about."""
        window = self.home()
        window.top_bar.show_phases(self.workflow_rows())
        window.show_page("home")
        self.assertEqual(self.steps(window), list(W.START.activity_ids))

    def test_with_no_workflow_menu(self):
        """The application's own workflow is builtin and the same for
        everybody: nothing to choose and nothing to edit."""
        window = self.home()
        self.assertFalse(window.top_bar._edit.isVisibleTo(window.top_bar))

    def test_and_the_shells_own_steps_open_its_doors(self):
        """They are served by Podlibre itself and open a dialog rather than a
        page, so `page_for` cannot answer for them and they would have read
        *needs a plugin* on the strip they were moved to."""
        window = self.home()
        for step in ("create_show", "add_show"):
            with self.subTest(step):
                opened = []
                window._shell_doors[step] = lambda: opened.append(True)
                window.top_bar.step_chosen.emit(step)
                self.assertEqual(opened, [True])

    def test_and_those_doors_are_the_librarys_own(self):
        """Asserted rather than stubbed, because what makes a podcast and
        what opens one are the two the library already had."""
        window = self.window()
        self.assertEqual(
            {step: door.__func__.__name__
             for step, door in window._shell_doors.items()},
            {"create_show": "create", "add_show": "add_existing"})


class TestWhatTheLogIsTold(WindowTestCase):
    """A log of failures cannot say what was being done when one happened.

    What the window knows and nothing else does is where the user went and
    which episode they were in, so those are its two lines.
    """

    def setUp(self):
        super().setUp()
        from podlibre import log as L
        self.L = L
        self.mine = L.Log()
        self.was, L.LOG = L.LOG, self.mine
        self.addCleanup(setattr, L, "LOG", self.was)

    def said(self) -> list:
        return [line.said for line in self.mine.lines()]

    def test_every_page_the_user_opens(self):
        window = self.window()
        window.show_page("shows")
        self.assertIn("page: shows", self.said())

    def test_with_the_step_it_was_opened_at(self):
        """One page serves several steps, so the page alone does not say
        which of them was opened."""
        window = self.window()
        window.show_page("show", step="episodes")
        self.assertIn("page: show (step: episodes)", self.said())

    def test_and_which_episode_was_opened(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=7)
        self.assertIn("episode 7: Pilot", self.said())

    def test_and_the_status_line_says_where_it_came_from(self):
        """A line with no source reads as something the application knows,
        rather than as what it put on screen."""
        window = self.window()
        window.set_status("Exported 3 episodes")
        line = [one for one in self.mine.lines()
                if one.said == "Exported 3 episodes"]
        self.assertEqual([one.source for one in line], ["status"])


class TestTheHistory(WindowTestCase):
    """The button beside Back, and the list it drops.

    Where you have been used to be kept in the breadcrumb, by adding a crumb
    on every step opened -- so the trail was a history and no longer a trail.
    """

    def test_both_ways_back_are_off_until_there_is_one(self):
        window = self.window()
        self.assertFalse(window.header.back_button.isEnabled())
        self.assertFalse(window.header.history_button.isEnabled())
        window.show_page("shows")
        self.assertTrue(window.header.back_button.isEnabled())
        self.assertTrue(window.header.history_button.isEnabled())

    def pages_visited(self, window):
        window.mount_page("one", QLabel("One"))
        window.mount_page("two", QLabel("Two"))
        for key in ("one", "two", "home"):
            window.show_page(key)

    def test_it_lists_where_you_have_been_most_recent_first(self):
        window = self.window(with_show=True)
        self.pages_visited(window)
        self.assertEqual([a.text() for a in window.history_menu().actions()],
                         [W.readable("two"), W.readable("one"),
                          W.readable("home")])

    def test_each_one_says_where_it_was_in_full(self):
        """The trail as it read at the time: "Metadata" six times over is a
        list of six identical rows, and which podcast and which episode is
        what tells them apart."""
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        window.remember_activities(
            {"import_audio": "mine", "chapters": "mine"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("mine",), title="Import audio"),
             W.Activity("chapters", W.SCOPE_EPISODE, "enrich",
                        provides=("mine",), title="Chapters")])
        window.open_activity("import_audio")
        # Away again, so the step that was open is the one just left.
        window.show_page("shows")
        self.assertEqual(
            [a.text() for a in window.history_menu().actions()][0],
            f"Ondes › {i18n.t('activity.episodes.title')} › Pilot"
            f" › Import audio")

    def test_one_row_per_place_however_often_you_went(self):
        """Working on an episode means going between a step and the form a
        dozen times, which filled the list with the same two lines."""
        window = self.window(with_show=True)
        window.mount_page("one", QLabel("One"))
        window.mount_page("two", QLabel("Two"))
        for key in ("one", "two", "one", "two", "home"):
            window.show_page(key)
        self.assertEqual([a.text() for a in window.history_menu().actions()],
                         [W.readable("two"), W.readable("one"),
                          W.readable("home")])

    def test_and_the_row_kept_is_the_latest_of_them(self):
        """The older of two identical rows goes nowhere the newer one does
        not, and going back to it would throw away more of the way back."""
        window = self.window(with_show=True)
        window.mount_page("one", QLabel("One"))
        window.mount_page("two", QLabel("Two"))
        for key in ("one", "two", "one", "home"):
            window.show_page(key)
        row, = [a for a in window.history_menu().actions()
                if a.text() == W.readable("one")]
        row.trigger()
        self.assertEqual(window.current_page(), "one")
        # The last visit to "one" was after "two", so "two" is still behind us.
        self.assertEqual([a.text() for a in window.history_menu().actions()],
                         [W.readable("two"), W.readable("one"),
                          W.readable("home")])

    def test_choosing_one_goes_there(self):
        window = self.window(with_show=True)
        self.pages_visited(window)
        window.history_menu().actions()[-1].trigger()
        self.assertEqual(window.current_page(), "home")

    def test_and_drops_what_came_after_it(self):
        """Or the list would be a record of everywhere you had been rather
        than the way back, and the back button would walk forwards."""
        window = self.window(with_show=True)
        self.pages_visited(window)
        window.history_menu().actions()[-1].trigger()
        self.assertEqual(window.history_menu().actions(), [])
        self.assertFalse(window.header.back_button.isEnabled())

    def test_a_plugins_page_is_named_by_the_step_it_serves(self):
        """A plugin's page has no name of its own, and "local audio" is not
        what the user clicked to get there."""
        window = self.window()
        window.mount_page("mine", QLabel("Mine"))
        window.top_bar.show_phases(self.workflow_rows())
        window.remember_activities(
            {"import_audio": "mine"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("mine",), title="Import audio")])
        window.open_activity("import_audio")
        window.show_page("shows")
        self.assertEqual([a.text() for a in window.history_menu().actions()][0],
                         "Import audio")


class TestThePluginsScreenScrolls(WindowTestCase):
    """Four plugins already run off the bottom of the window, and a card is
    a dozen lines tall."""

    def rows(self, how_many: int) -> list:
        return [plugin_row(id=f"p{n}", name=f"Plugin {n}",
                           description="A plugin that does something useful.",
                           steps=["One", "Two"], fields=["a", "b"],
                           uses=["audio"]) for n in range(how_many)]

    def page(self, how_many: int):
        """The plugins pane, on screen with its cards in it.

        Shown, and opened on its section of Settings: a pane two stacks deep
        that nothing has laid out reports the same height whatever is in it,
        because a word-wrapped label says one line until it is told how wide
        it is.
        """
        window = self.window()
        window.resize(900, 560)
        window.show()
        self.addCleanup(window.hide)
        window.open_settings("nav.plugins")
        window.plugins_page.set_plugins(self.rows(how_many))
        QApplication.processEvents()
        return window.plugins_page

    def test_the_cards_are_in_a_scroll_area(self):
        from PySide6.QtWidgets import QScrollArea

        self.assertEqual(len(self.page(6).findChildren(QScrollArea)), 1)

    def test_the_whole_page_scrolls_and_not_just_the_cards(self):
        """Heading and caveat included.

        With them standing still above the list, a window with the drawer
        open gave six plugins a letterbox of a hundred pixels to be read
        through while a third of the screen was held by four lines that do
        not change. The caveat is still the first thing on the page, which
        is when it is read.
        """
        from PySide6.QtWidgets import QScrollArea

        page = self.page(6)
        scroll, = page.findChildren(QScrollArea)
        inside = [label.text() for label in scroll.widget().findChildren(QLabel)]
        self.assertIn(i18n.t("uses.caveat"), inside)
        self.assertIn(i18n.t("plugins.title"), inside)

    def test_the_cards_keep_their_height_rather_than_being_squashed(self):
        """A word-wrapped label in a scroll area reports one line until it is
        told how wide it is, and the cards draw on top of one another."""
        from PySide6.QtWidgets import QScrollArea

        one, many = self.page(1), self.page(8)
        tall = [p.findChildren(QScrollArea)[0].widget().sizeHint().height()
                for p in (one, many)]
        # Per card, so that the page's own heading -- which is inside the
        # scroll area too -- does not flatter the measurement.
        self.assertGreater((tall[1] - tall[0]) / 7, 80,
                           "the cards were compressed")

    def test_and_there_really_is_something_to_scroll(self):
        """What the cards ask for is not what the user can reach.

        The page has to ask to be taller than the window it is in, or
        sixteen cards are laid out inside one viewport with nothing to
        scroll -- and the height each card reports is unchanged, so the test
        above stays green while fifteen of them are out of reach.
        """
        from PySide6.QtWidgets import QScrollArea

        window = self.window()
        window.resize(900, 560)
        window.show()
        self.addCleanup(window.hide)
        window.open_settings("nav.plugins")
        window.plugins_page.set_plugins(self.rows(16))
        QApplication.processEvents()
        scroll, = window.plugins_page.findChildren(QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0,
                           "sixteen cards fitted inside one viewport")


class TestWhatAPluginWaitsFor(WindowTestCase):
    """Plugins never import one another, so the only dependency one can have
    on another is a field it requires and another declares."""

    def said(self, row) -> str:
        window = self.window()
        window.plugins_page.set_plugins([row])
        return " ".join(label.text() for label
                        in window.plugins_page.findChildren(QLabel))

    def test_a_plugin_that_waits_for_nothing_says_nothing(self):
        self.assertNotIn(i18n.t("plugins.needs", fields=""),
                         self.said(plugin_row()))

    def test_one_that_does_says_what_and_from_whom(self):
        said = self.said(plugin_row(needs=["audio_file, from Local audio"]))
        self.assertIn("audio_file, from Local audio", said)


class TestTheAboutWindow(WindowTestCase):
    """`app.about` was a command with nothing behind it.

    It is also where a GPLv3 project funded by a public grant says so, which
    is part of what the funding asks for.
    """

    def about(self):
        from podlibre import __version__
        from podlibre.ui.screens import AboutWindow

        page = AboutWindow(__version__)
        self.addCleanup(page.deleteLater)
        return page

    def said(self, page) -> str:
        return " ".join(label.text() for label in page.findChildren(QLabel))

    def test_the_command_opens_it(self):
        """It reached nothing at all: the signal had no listener."""
        window = self.window()
        podlibre.__main__.add_about(window)
        opened = []
        with mock.patch("podlibre.ui.screens.AboutWindow.exec",
                        lambda self: opened.append(self)):
            window.about_requested.emit()
        self.assertEqual(len(opened), 1)
        self.assertIn("Podlibre", self.said(opened[0]))

    def test_it_wears_the_logo(self):
        marks = [label for label in self.about().findChildren(QLabel)
                 if not label.pixmap().isNull()]
        self.assertEqual(len(marks), 1, "the logo is not on the About window")
        pixmap = marks[0].pixmap()
        self.assertGreater(pixmap.height(), pixmap.width(),
                           "the logo is taller than it is wide")

    def test_it_says_which_version_this_is(self):
        from podlibre import __version__

        self.assertIn(__version__, self.said(self.about()))

    def test_it_says_the_licence_and_who_paid_for_it(self):
        said = self.said(self.about())
        self.assertIn("GPLv3", said)
        self.assertIn("NLnet", said)

    def test_its_links_go_somewhere_real(self):
        from podlibre.ui.screens import AboutWindow

        said = self.said(self.about())
        for address in (AboutWindow.DOCUMENTATION, AboutWindow.SOURCE):
            self.assertTrue(address.startswith("https://"), address)
            self.assertIn(address, said)


class TestAPluginsPage(WindowTestCase):
    """A plugin may say where to read more about it."""

    def test_a_plugin_with_a_page_offers_it(self):
        window = self.window()
        window.plugins_page.set_plugins(
            [plugin_row(homepage="https://example.org/mood")])
        said = [b.toolTip() for b in
                window.plugins_page.findChildren(QPushButton)]
        self.assertIn("https://example.org/mood", said)

    def test_one_without_offers_nothing(self):
        """A link to nowhere is worse than no link."""
        window = self.window()
        window.plugins_page.set_plugins([plugin_row()])
        said = " ".join(label.text() for label
                        in window.plugins_page.findChildren(QLabel))
        self.assertNotIn("Visit its page", said)


class TestTheRibbonsButtons(WindowTestCase):
    """The strip's steps looked like buttons and were labels.

    The worst of both: the colour said "press me" and pressing did not even
    say no.
    """

    def episode(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        return window

    def chips(self, window) -> list:
        from podlibre.ui.window import Chip

        return window.top_bar.findChildren(Chip)

    def test_every_step_is_something_you_can_click(self):
        window = self.episode()
        self.assertTrue(self.chips(window), "the strip has no steps on it")
        for chip in self.chips(window):
            self.assertEqual(chip.cursor().shape(),
                             Qt.CursorShape.PointingHandCursor, chip.text())

    def click(self, widget) -> None:
        """A real mouse press and release, not the signal underneath.

        Emitting `clicked` tests that something is connected to it and
        nothing about whether a click arrives: these phases were labels for
        weeks, and a test written that way passed the whole time.
        """
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        QApplication.processEvents()

    def chip_named(self, window, name: str):
        return next(c for c in self.chips(window) if c.text() == name)

    def tagger(self, window):
        """A plugin serving one step, so a chip has somewhere to go."""
        window.mount_page("tagger", QLabel("Tagger"))
        window.remember_activities(
            {"chapters": "tagger"},
            [W.Activity("chapters", W.SCOPE_EPISODE, "enrich",
                        provides=("tagger",), title="Chapters")])

    def test_clicking_one_opens_that_step(self):
        """The step itself, not "whichever step in this phase has a page",
        which is a guess made on the user's behalf."""
        window = self.episode()
        self.tagger(window)
        window.open_settings("nav.plugins")

        self.click(self.chip_named(window, "Chapters"))
        self.assertEqual(window.current_page(), "tagger")

    def test_and_the_trail_says_where_that_came_from(self):
        window = self.episode()
        self.tagger(window)
        self.click(self.chip_named(window, "Chapters"))
        self.assertEqual(window.header.trail()[-1], "Chapters")

    def test_a_step_nothing_can_serve_yet_says_so(self):
        """Rather than going quiet, which is how these came to look dead.

        It used to go straight to the Plugins screen, which is the
        application answering a click with a page nobody asked for: the
        box says why first, and leaves you where you are.
        """
        from PySide6.QtWidgets import QMessageBox

        window = self.episode()
        window.remember_activities({})
        window.show_page("shows")
        self.click(self.chip_named(window,
                                   i18n.t("activity.transcribe.title")))
        self.assertEqual(window.status.text(), i18n.t("workflow.needs_plugin"))
        self.assertEqual(window.current_page(), "shows")
        box, = window.findChildren(QMessageBox)
        self.addCleanup(box.deleteLater)
        self.assertEqual(box.text(), i18n.t("workflow.needs_plugin"))

    def test_and_its_chip_says_which_plugin_it_wants(self):
        """The tooltip is where the reason goes: the chip has room for the
        step's name and nothing else."""
        from podlibre.ui.window import WorkflowBar

        bar = WorkflowBar()
        self.addCleanup(bar.deleteLater)
        bar.explain_block = lambda step: f"nothing serves {step}"
        bar.show_phases([("prepare", W.STATE_NEEDS_PLUGIN,
                          [(W.Activity("transcribe"), W.STATE_NEEDS_PLUGIN)])])
        chip = bar._chips["transcribe"]
        self.assertIn("nothing serves transcribe", chip.toolTip())
        self.assertIn(i18n.t("workflow.plugin_tip"), chip.toolTip())
        self.assertEqual(chip.property("state"), W.STATE_NEEDS_PLUGIN)

    def test_with_no_episode_open_it_opens_the_step_itself(self):
        """The strip shows the *show's* steps then -- describing it, its
        episodes, publishing it -- which the episode's page does not hold.
        It used to refuse, which is how the screen people land on came to
        have a row of coloured buttons that did nothing."""
        window = self.window()
        show = Show.create(os.path.join(self.tmp, "S2"), "S2")
        self.addCleanup(show.close)
        rows = W.phase_progress(W.SHOW_WORKFLOW, W.registry(),
                                W.Context(show, None), set())
        window.remember_activities({})
        window.top_bar.show_phases(rows)
        window.open_settings("nav.plugins")

        self.click(self.chips(window)[0])
        self.assertEqual(window.current_page(), "show_details")

    def test_the_workflow_menu_opens_the_editor_first(self):
        """The button is a menu now -- which workflow this is, and the
        others to use instead -- and editing this one is its first item."""
        window = self.episode()
        window.mount_page("workflow_editor", QLabel("Editor"))
        menu = window.top_bar.workflow_menu()
        self.addCleanup(menu.deleteLater)
        menu.actions()[0].trigger()
        self.assertEqual(window.current_page(), "workflow_editor")


class TestTheStripSaysWhereYouAre(WindowTestCase):
    """It said how every step was going and nothing at all about which one
    you were in -- on the one control whose job that is."""

    def chips(self, window) -> list:
        from podlibre.ui.window import Chip

        return window.top_bar.findChildren(Chip)

    def marked(self, window) -> list:
        return [c.text() for c in self.chips(window) if c.property("current")]

    def episode(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        return window

    def test_the_step_whose_page_is_open_is_the_marked_one(self):
        """Opening an episode lands on its first step with a page, which is
        `metadata`."""
        window = self.episode()
        self.assertEqual(self.marked(window),
                         [i18n.t("activity.metadata.title")])

    def test_the_mark_follows_you(self):
        window = self.episode()
        window.mount_page("tagger", QLabel("Tagger"))
        window.remember_activities(
            {"import_audio": "tagger"},
            [W.Activity("import_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("tagger",), title="Import audio")])
        window.open_activity("import_audio")
        self.assertEqual(self.marked(window), ["Import audio"])

    def test_a_page_serving_two_steps_marks_the_one_you_opened(self):
        """One page can serve steps in two phases, so the page alone cannot
        say which of them you went to: the mark stayed on the first."""
        window = self.episode()
        window.mount_page("both", QLabel("Both"))
        window.remember_activities(
            {"filter_audio": "both", "chapters": "both"},
            [W.Activity("filter_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("both",)),
             W.Activity("chapters", W.SCOPE_EPISODE, "enrich",
                        provides=("both",))])
        window.open_activity("chapters")
        self.assertEqual(self.marked(window),
                         [i18n.t("activity.chapters.title")])

    def test_a_step_nothing_serves_offers_the_plugins(self):
        """Which is the work that would make it open. Saying "needs a
        plugin" and staying put left the user to guess where to go -- and
        going there unasked answered a click with a page nobody wanted."""
        from PySide6.QtWidgets import QMessageBox

        window = self.episode()
        window.remember_activities({})
        window.show_page("shows")
        window.explain_block = lambda step: f"nothing serves {step}"
        window.open_activity("transcribe")
        self.assertEqual(window.status.text(), i18n.t("workflow.needs_plugin"))
        self.assertEqual(self.marked(window), [])

        box, = window.findChildren(QMessageBox)
        self.assertEqual(box.text(), "nothing serves transcribe")
        self.assertEqual(window.current_page(), "shows")
        buttons = {box.buttonRole(one): one.text() for one in box.buttons()}
        self.assertEqual(buttons, {
            QMessageBox.ButtonRole.RejectRole: i18n.t("window.close"),
            QMessageBox.ButtonRole.AcceptRole: i18n.t("nav.plugins")})
        plugins, = [one for one in box.buttons()
                    if box.buttonRole(one) is QMessageBox.ButtonRole.AcceptRole]
        plugins.click()
        self.assertEqual(window.current_page(), "settings")

    def test_a_page_that_is_no_part_of_the_workflow_marks_nothing(self):
        """Rather than leaving the last one lit, which would say you were
        somewhere you had left."""
        window = self.episode()
        window.show_page("shows")
        self.assertEqual(self.marked(window), [])

    def test_the_podcasts_steps_are_a_chip_each(self):
        """Describe it, its episodes, publish it."""
        window = self.window()
        show = Show.create(os.path.join(self.tmp, "S3"), "S3")
        self.addCleanup(show.close)
        # With a publisher installed: publishing is a plugin's step, and
        # an unserved one would be drawn as `needs_plugin` instead.
        window.top_bar.show_phases(
            W.phase_progress(W.SHOW_WORKFLOW, self.everything(),
                             W.Context(show, None), {"everything"}))
        self.assertEqual([c.text() for c in self.chips(window)],
                         [i18n.t("activity.show_metadata.title"),
                          i18n.t("activity.episodes.title"),
                          i18n.t("activity.publish_show.title")])


class TestTheStepsAreDrawnWithTheirIcons(WindowTestCase):
    """Every activity names an icon, and for a milestone nothing drew any of
    them: the workflow -- the screen Podlibre is built around -- was a wall of
    words, and eleven of the fourteen names raised when asked for."""

    def marks(self, window) -> list:
        from PySide6.QtWidgets import QLabel

        return window.workflow_page.findChildren(QLabel, "StepIcon")

    def steps(self, window) -> list:
        from PySide6.QtWidgets import QLabel

        return window.workflow_page.findChildren(QLabel, "StepName")

    def test_every_step_on_the_page_is_drawn_with_one(self):
        window = self.window()
        window.show_episode("Pilot", "0 of 13", self.workflow_rows(),
                            show_name="Ondes", episode_id=1)
        marks = self.marks(window)
        self.assertEqual(len(marks), len(self.steps(window)))
        self.assertTrue(marks, "the workflow page drew no steps")
        for mark in marks:
            self.assertFalse(mark.pixmap().isNull())

    def test_a_step_that_names_no_icon_is_drawn_with_the_generic_one(self):
        """A plugin's step, invented today, with no glyph named for it.

        A blank where every other row has a mark reads as a step with
        something wrong with it, and a plugin should not have to learn the
        name of a glyph to be drawn like everything around it.
        """
        window = self.window()
        rows = [("prepare", W.STATE_READY,
                 [(W.Activity("tag_mood", W.SCOPE_EPISODE, "prepare"),
                   W.STATE_READY)])]
        window.workflow_page.show_workflow("Pilot", "", rows)
        mark, = self.marks(window)
        self.assertFalse(mark.pixmap().isNull())
        self.assertEqual(mark.property("icon_name"), W.DEFAULT_ICON)
        self.assertEqual(mark.width(), icons.SIZE)


class TestWhereTheStripsControlsSit(WindowTestCase):
    """The workflow's own menu is at the far end, and the two arrows that
    move the row are at the end each of them moves towards.

    The arrow back comes before the first step. Nothing used to -- not a
    title, not an arrow, because the side the eye starts from is where the
    work belongs -- but an arrow pointing back, parked at the right-hand
    end, points off the strip at the workflow's name. It is there only when
    there is something behind the row's left edge to go back to.
    """

    def bar(self):
        window = self.window()
        window.top_bar.show_phases(self.workflow_rows())
        window.resize(1100, 760)
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        return window

    def order(self, window) -> list:
        return widgets_in(window.top_bar._outer)

    def test_the_steps_come_first(self):
        """After the arrow back, which is a control for the strip itself
        rather than anything on it."""
        window = self.bar()
        self.assertEqual(self.order(window)[:2],
                         [window.top_bar._back, window.top_bar._scroll])

    def test_and_the_arrow_on_is_past_them(self):
        window = self.bar()
        self.assertIs(self.order(window)[-2], window.top_bar._ahead)

    def test_edit_is_at_the_far_end(self):
        window = self.bar()
        self.assertIs(self.order(window)[-1], window.top_bar._edit)


class TestTheStripMovesWithoutABar(WindowTestCase):
    """More steps than fit is the ordinary case, and the strip used to say so
    with a scrollbar under the chips.

    With a row only a little wider than the window its handle was nearly the
    width of the window: a rule across the header, heavier than the steps
    above it. The wheel moves the strip instead, and opening a step brings it
    into view, so what the bar was there for still happens.
    """

    def strip(self, width: int = 700):
        window = self.window()
        window.top_bar.show_phases(self.workflow_rows())
        window.resize(width, 760)
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        bar = window.top_bar._scroll.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 0,
                           "nothing to scroll: these tests prove nothing")
        return window

    def in_view(self, window, step: str) -> bool:
        chip = window.top_bar._chips[step]
        port = window.top_bar._scroll.viewport()
        left = chip.mapTo(port, QPoint(0, 0)).x()
        return left >= 0 and left + chip.width() <= port.width()

    def test_there_is_no_bar_under_the_chips(self):
        window = self.strip()
        self.assertEqual(window.top_bar._scroll.horizontalScrollBarPolicy(),
                         Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def test_and_the_strip_is_only_as_tall_as_its_row(self):
        """The height the bar was taking is the header's again."""
        window = self.strip()
        row = window.top_bar._inner.sizeHint().height()
        self.assertLessEqual(window.top_bar._scroll.height(), row + 8)

    def test_but_the_wheel_moves_it_sideways(self):
        """Qt sends a vertical wheel to the vertical scrollbar, which here
        has nothing to scroll: without forwarding it the wheel did nothing."""
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent

        window = self.strip()
        bar = window.top_bar._scroll.horizontalScrollBar()
        bar.setValue(0)
        turn = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0),
                           QPoint(0, -120), Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier,
                           Qt.ScrollPhase.NoScrollPhase, False)
        # To the viewport, which is where a real wheel lands: the scroll
        # area itself does not handle the event, it forwards it from there.
        QApplication.sendEvent(window.top_bar._scroll.viewport(), turn)
        self.assertGreater(bar.value(), 0)

    def test_two_arrows_move_it_for_the_mouse_with_no_wheel(self):
        """A wheel is not the only mouse there is, and nothing on the strip
        said it could be scrolled at all."""
        window = self.strip()
        bar = window.top_bar._scroll.horizontalScrollBar()
        bar.setValue(0)
        window.top_bar._ahead.click()
        moved = bar.value()
        self.assertGreater(moved, 0)
        window.top_bar._back.click()
        self.assertLess(bar.value(), moved)

    def test_and_by_exactly_one_step_at_a_time(self):
        """Leaving that step flush against the edge. A windowful at a time
        left a different name cut in half at each end on every press."""
        window = self.strip()
        bar = window.top_bar._scroll.horizontalScrollBar()
        bar.setValue(0)
        QApplication.processEvents()
        starts = sorted(chip.x() for chip in window.top_bar._chips.values())
        window.top_bar._ahead.click()
        self.assertEqual(bar.value(), starts[1])
        window.top_bar._ahead.click()
        self.assertEqual(bar.value(), starts[2])
        window.top_bar._back.click()
        self.assertEqual(bar.value(), starts[1])

    def test_and_they_are_there_only_when_there_is_more_than_fits(self):
        window = self.strip()
        self.assertTrue(window.top_bar._ahead.isVisible())
        window.top_bar.show_phases(
            [("prepare", W.STATE_READY,
              [(W.Activity("metadata", W.SCOPE_EPISODE, "prepare"),
                W.STATE_READY)])])
        QApplication.processEvents()
        self.assertFalse(window.top_bar._ahead.isVisible())

    def test_and_each_one_goes_when_there_is_nowhere_that_way(self):
        """At the left-hand end there is no going back, and an arrow that
        does nothing when it is pressed is furniture nobody can read."""
        window = self.strip()
        bar = window.top_bar._scroll.horizontalScrollBar()
        bar.setValue(bar.minimum())
        QApplication.processEvents()
        self.assertFalse(window.top_bar._back.isVisible())
        self.assertTrue(window.top_bar._ahead.isVisible())
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        self.assertTrue(window.top_bar._back.isVisible())
        self.assertFalse(window.top_bar._ahead.isVisible())

    def test_but_an_arrow_that_goes_keeps_its_place(self):
        """Giving the space back widens the row, which lowers how far it
        can be scrolled, which drags it back from the end it has just
        reached -- so pressing *on* at the last step would leave the strip
        short of the end, every time."""
        window = self.strip()
        bar = window.top_bar._scroll.horizontalScrollBar()
        bar.setValue(bar.maximum() // 2)
        QApplication.processEvents()
        width, reach = window.top_bar._scroll.width(), bar.maximum()
        for where in (bar.maximum(), bar.minimum()):
            bar.setValue(where)
            QApplication.processEvents()
            self.assertEqual(window.top_bar._scroll.width(), width)
            self.assertEqual(bar.maximum(), reach)
            self.assertEqual(bar.value(), where)

    def test_and_the_step_you_open_is_brought_into_view(self):
        """The strip's own way of following the work, now that there is no
        bar to drag: open a step from anywhere and the row moves to it."""
        window = self.strip()
        last = window.top_bar.steps()[-1][1].id
        self.assertFalse(self.in_view(window, last),
                         "it was on screen already")
        window.top_bar.mark_current(last)
        QApplication.processEvents()
        self.assertTrue(self.in_view(window, last))


class TestTheStripShowsBothLevels(WindowTestCase):
    """A podcast is made by working through its episodes, so the strip carries
    both: the podcast's steps, then the open episode's after them.

    It used to draw one level and offer an arrow out of it, which meant that
    inside an episode there was nothing on screen about the podcast it belonged
    to, and at the podcast's level nothing about the episode last worked on.
    """

    def apply_the_sheet(self, window) -> None:
        """The strip as it is really drawn, because one of these is about
        a size and sizes live in the stylesheet."""
        from podlibre import paths as _paths
        from podlibre.ui import theme as T

        window.setStyleSheet(T.stylesheet(T.discover(_paths.THEMES)["light"]))
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()

    def levels(self):
        """``(the podcast's rows, one episode's rows)``, everything served."""
        show = Show.create(os.path.join(self.tmp, "Both"), "Both")
        self.addCleanup(show.close)
        episode = show.add_episode("Le son du silence")
        known = self.everything()
        return (W.phase_progress(W.SHOW_WORKFLOW, known,
                                 W.Context(show, None), {"everything"}),
                W.phase_progress(EVERY_STEP, known,
                                 W.Context(show, episode.id), {"everything"}))

    def chips(self, window) -> list:
        from podlibre.ui.window import Chip

        return [c.text() for c in window.top_bar.findChildren(Chip)]

    def drawn(self, window) -> list:
        """What is on the strip, in order, chips and separator alike."""
        from podlibre.ui.window import Chip

        row = []
        for n in range(window.top_bar._strip.count()):
            widget = window.top_bar._strip.itemAt(n).widget()
            if isinstance(widget, (Chip, QLabel)):
                row.append(widget.text())
        return row

    def both(self):
        window = self.window()
        above, inside = self.levels()
        window.top_bar.show_phases(above, inside=inside,
                                   through=MainWindow.THE_EPISODES)
        return window

    def test_the_podcasts_steps_come_first_then_the_episodes(self):
        window = self.both()
        drawn = self.chips(window)
        self.assertEqual(drawn[0], i18n.t("activity.show_metadata.title"))
        self.assertEqual(drawn[-1], i18n.t("activity.metadata.title"))
        self.assertIn(i18n.t("activity.import_audio.title"), drawn)

    def row(self, window) -> list:
        """What the strip holds, in order. The last item is the stretch
        that keeps the chips together, and it is not a widget."""
        return [one for one in widgets_in(window.top_bar._strip)
                if one is not None]

    def seam(self, window):
        """The one thing on the row that is not a step."""
        found, = [one for one in self.row(window)
                  if one.objectName() == "BarLevel"]
        return found

    def test_with_a_seam_between_them(self):
        """So the strip says where the podcast stops and the episode begins."""
        window = self.both()
        row = self.row(window)
        at = row.index(self.seam(window))
        self.assertEqual(row[at - 1].text(),
                         i18n.t("activity.publish_show.title"))
        self.assertEqual(row[at + 1].text(),
                         i18n.t("activity.import_audio.title"))

    def test_and_it_is_two_hairlines_the_height_of_the_row(self):
        """It was a glyph set half again as large as the names around it,
        which is a lot of ink for a join -- and the tallest thing on the
        strip, so the strip was as tall as the punctuation."""
        from podlibre.ui.window import Chip

        window = self.both()
        self.apply_the_sheet(window)
        seam = self.seam(window)
        chip = window.top_bar.findChildren(Chip)[0]
        self.assertGreater(seam.height(), chip.height())
        self.assertEqual(seam.height(), window.top_bar._inner.height())
        bars = seam.bars(seam.width(), seam.height(), 1.0)
        self.assertEqual(len(bars), 2)
        for _at, _top, wide, tall in bars:
            self.assertEqual(wide, 1)
            self.assertEqual(tall, seam.height())
        # Air between them, and more of it on either side: a join wants
        # room around it more than it wants weight.
        (first, _, hair, _), (second, *_) = bars
        between = second - first - hair
        self.assertGreater(between, 0)
        self.assertGreater(first, between)
        self.assertGreater(seam.width() - second - hair, between)

    def test_and_the_two_are_the_same_on_a_screen_at_any_scale(self):
        """They were two one-pixel frames, and a frame is a whole *logical*
        pixel: at 1.25x they landed on different fractions of a device
        pixel and rounded to different widths, so one bar on screen was
        twice the other."""
        from podlibre.ui.window import _Seam

        for ratio in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0):
            (first, _, one, tall), (second, _, two, _) = _Seam.bars(
                22, 28, ratio)
            self.assertEqual(one, two, f"at {ratio}x")
            self.assertGreaterEqual(second - first - one, one, f"at {ratio}x")
            self.assertEqual(tall, round(28 * ratio), f"at {ratio}x")

    def test_and_the_strip_is_still_tall_enough_for_it(self):
        """The row has a fixed height, so anything on it taller than the
        chips would be cut off."""
        window = self.both()
        self.apply_the_sheet(window)
        self.assertLessEqual(window.top_bar._inner.sizeHint().height(),
                             window.top_bar._scroll.height())

    def test_the_strip_scrolls_rather_than_squeezing_its_steps(self):
        """Eleven chips do not fit an 1100-pixel window, so the row scrolls.

        Squeezed instead, every name on it is cut off mid-word -- *Describe
        th*, *Publish loca*, *Reduce noi* -- which reads as an interface
        that is broken rather than as a row that goes on.
        """
        from podlibre.ui.window import Chip

        window = self.both()
        self.apply_the_sheet(window)
        window.resize(1100, 720)
        QApplication.processEvents()
        for chip in window.top_bar.findChildren(Chip):
            self.assertGreaterEqual(chip.width(), chip.sizeHint().width(),
                                    f"{chip.text()} was squeezed")

    def test_the_step_the_episode_hangs_off_is_in_brackets(self):
        """It is not a step you are in so much as the way you came."""
        window = self.both()
        self.assertIn("(%s)" % i18n.t("activity.episodes.title"),
                      self.chips(window))

    def test_and_not_when_only_one_level_is_drawn(self):
        window = self.window()
        above, _inside = self.levels()
        window.top_bar.show_phases(above)
        self.assertIn(i18n.t("activity.episodes.title"), self.chips(window))
        self.assertEqual([one for one in self.row(window)
                          if one.objectName() == "BarLevel"], [])

    def test_the_first_step_is_the_episodes_own(self):
        """`open_first_step` walks the strip, and the podcast's steps are on
        it now: opening an episode landed on describing the podcast."""
        window = self.both()
        window.mount_page("audio", QLabel("Audio"))
        window.mount_page("details", QLabel("Details"))
        window.remember_activities({"import_audio": "audio",
                                    "show_metadata": "details"})
        window.open_first_step()
        self.assertEqual(window.current_page(), "audio")

    def test_both_levels_are_clickable(self):
        window = self.both()
        window.mount_page("details", QLabel("Details"))
        window.remember_activities({"show_metadata": "details"})
        window.top_bar.step_chosen.emit("show_metadata")
        self.assertEqual(window.current_page(), "details")

    def test_opening_an_episode_draws_both(self):
        """End to end, because the window is handed the podcast's rows
        rather than reading them: the show file is the launcher's to
        traverse, and it traversed one level."""
        from podlibre.__main__ import open_episode

        show = Show.create(os.path.join(self.tmp, "Launched"), "Launched")
        self.addCleanup(show.close)
        episode = show.add_episode("Le son du silence")
        window = self.window()
        window.current_show = show
        open_episode(window, show, episode.id)
        drawn = self.chips(window)
        # The podcast's level, the way it came, and the episode's.
        self.assertIn(i18n.t("activity.show_metadata.title"), drawn)
        self.assertIn("(%s)" % i18n.t("activity.episodes.title"), drawn)
        self.assertIn(i18n.t("activity.metadata.title"), drawn)


class TestHowWideTheWindowIs(WindowTestCase):
    """The user's to decide, and nothing inside it may push it wider.

    A label asks for room for all of its words, and a window is never
    allowed to be narrower than the things in it: a podcast with a long
    name, or a plugin saying something long in the status line, grew the
    window past the edge of the screen and left it there with no way back.
    """

    LONG = ("Ondes Courtes, une emission sur le silence et ce qu'il en reste "
            "quand on a fini d'ecouter les autres parler de leur silence")

    def shown(self):
        """A window on screen, which is the only state this can be asked
        of: a window never shown has not laid itself out, so its minimum
        answers for nothing in it and every one of these tests passes.
        """
        window = self.window()
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        return window

    def no_wider(self, window, was: int) -> None:
        """The minimum has not moved, and nor has the window itself.

        Both, because the fault had two halves: the minimum grew, and Qt
        then widened the window to obey it.
        """
        QApplication.processEvents()
        self.assertEqual(window.minimumSizeHint().width(), was,
                         "something inside asked for more room")
        self.assertLessEqual(window.width(), MainWindow.WANTED[0])

    def test_it_opens_no_wider_than_the_screen(self):
        from PySide6.QtWidgets import QApplication as App

        room = App.primaryScreen().availableGeometry()
        window = self.window()
        self.assertLessEqual(window.width(), room.width())
        self.assertLessEqual(window.height(), room.height())
        self.assertEqual(window.width(),
                         min(MainWindow.WANTED[0], room.width()))

    def test_a_long_status_line_does_not_widen_it(self):
        window = self.shown()
        was = window.minimumSizeHint().width()
        window.set_status(self.LONG)
        window.open_panel("log")
        self.no_wider(window, was)
        self.assertEqual(window.status.text(), self.LONG,
                         "the whole of it is still there to be read")

    def test_nor_does_a_long_page_title(self):
        window = self.shown()
        was = window.minimumSizeHint().width()
        window.show_episode(self.LONG, "0 of 13", self.workflow_rows(),
                            show_name=self.LONG, episode_id=1)
        window.show_page("workflow")
        self.no_wider(window, was)
        self.assertEqual(window.workflow_page.title.text(), self.LONG)

    def test_nor_a_long_name_in_the_sidebar(self):
        """Asked of the entry itself rather than of the window.

        The sidebar is a column of a set width and the name is painted
        elided to fit it, but QPushButton asks for room for the whole of
        its text: 732 pixels for the name below, from inside a column 240
        wide. It sits under the window's own floor today, which is the
        kind of margin that disappears when something else is fixed.
        """
        window = self.shown()
        path = os.path.join(self.tmp, "Long")
        Show.create(path, self.LONG).close()
        window.library.add(path, self.LONG)
        window.refresh_sidebar()
        QApplication.processEvents()
        entry, = [button for button in window.sidebar.findChildren(
            QPushButton) if button.text() == self.LONG]
        self.assertLess(entry.minimumSizeHint().width(),
                        entry.fontMetrics().horizontalAdvance(self.LONG))
        self.assertLessEqual(entry.minimumSizeHint().width(),
                             MainWindow.SIDEBAR_WIDTH)


class TestHidingTheRibbon(WindowTestCase):
    """The button in the header takes the strip away, and brings it back.

    Away means away: the row goes entirely rather than leaving a thin
    remainder. That is possible only because the control that brings it back
    does not live on the strip -- one that did would go with it. It sits
    beside the sidebar's, because it is the same kind of control: furniture
    of the window rather than anything to do with the podcast on screen.
    """

    def bar(self):
        # Kept, because the rows are made from a show file in a folder
        # of its own and a test that draws twice would make it twice.
        self.rows = self.workflow_rows()
        window = self.window()
        window.top_bar.show_phases(self.rows)
        window.show()
        self.addCleanup(window.hide)
        QApplication.processEvents()
        return window

    def test_the_button_takes_it_away(self):
        window = self.bar()
        window.header.workflow_button.click()
        QApplication.processEvents()
        self.assertTrue(window.top_bar.isHidden())

    def test_and_brings_it_back(self):
        window = self.bar()
        window.header.workflow_button.click()
        window.header.workflow_button.click()
        QApplication.processEvents()
        self.assertFalse(window.top_bar.isHidden())

    def test_the_control_is_not_on_the_strip_it_hides(self):
        """On the strip it would vanish with it, leaving no way back."""
        window = self.bar()
        window.header.workflow_button.click()
        QApplication.processEvents()
        self.assertFalse(window.header.workflow_button.isHidden())

    def test_it_sits_beside_the_sidebars_own(self):
        """The same control for the other half of the furniture, so the two
        are read as one pair rather than hunted for separately."""
        window = self.window()
        order = widgets_in(window.header.layout())
        self.assertEqual(order.index(window.header.sidebar_button) + 1,
                         order.index(window.header.workflow_button))

    def test_it_says_so_while_the_strip_is_there(self):
        """Pressed while the thing it shows is there, like the sidebar's.

        The handle it replaced carried a plus or a minus of its own and the
        strip hid itself whenever it had no steps, so the two disagreed about
        which way the control went.
        """
        window = self.bar()
        self.assertTrue(window.header.workflow_button.isChecked())
        window.header.workflow_button.click()
        self.assertFalse(window.header.workflow_button.isChecked())

    def test_it_stays_away_when_the_page_changes(self):
        window = self.bar()
        window.header.workflow_button.click()
        window.open_settings("nav.plugins")
        QApplication.processEvents()
        self.assertTrue(window.top_bar.isHidden())

    def test_it_stays_away_when_another_workflow_is_drawn(self):
        """The strip is drawn again every time a step is finished or a
        podcast is opened, and it used to come back with it: the fold was
        the widget's own visibility, which the next draw overwrote."""
        window = self.bar()
        window.header.workflow_button.click()
        window.top_bar.show_phases(self.rows)
        QApplication.processEvents()
        self.assertTrue(window.top_bar.isHidden())
        self.assertFalse(window.header.workflow_button.isChecked())

    def test_it_is_remembered(self):
        window = self.bar()
        window.header.workflow_button.click()
        self.assertEqual(QSettings().value("ui/workflow"), "closed")
        kept = self.window()
        kept.top_bar.show_phases(self.rows)
        self.assertTrue(kept.top_bar.isHidden())

    def test_it_can_be_hidden_without_being_remembered(self):
        """So a screenshot or a test does not change what the user chose."""
        window = self.bar()
        window.toggle_workflow_bar(remember=False)
        self.assertIsNone(QSettings().value("ui/workflow"))

    def test_it_says_what_it_does_and_which_key_does_it(self):
        window = self.window()
        self.assertEqual(window.header.workflow_button.toolTip(),
                         "Show or hide the workflow  (Ctrl+Shift+B)")

    def test_the_menu_edits_the_workflow(self):
        window = self.bar()
        window.mount_page("workflow_editor", QLabel("Editor"))
        menu = window.top_bar.workflow_menu()
        self.addCleanup(menu.deleteLater)
        menu.actions()[0].trigger()
        self.assertEqual(window.current_page(), "workflow_editor")

    def test_the_menu_is_on_the_strip_so_it_goes_with_it(self):
        """It is the workflow's own menu, so it belongs to the workflow: put
        away with the strip rather than left in the header with nothing to
        act on."""
        window = self.bar()
        self.assertTrue(window.top_bar._edit.isVisible())
        window.header.workflow_button.click()
        QApplication.processEvents()
        # isVisible, not isHidden: hiding a parent does not set the child's own
        # hidden flag, so isHidden would be False with the strip put away.
        self.assertFalse(window.top_bar._edit.isVisible())


class TestEmptyingALayoutLeavesNoWindowBehind(WindowTestCase):
    """What a redraw throws away must be hidden before it is unparented.

    A widget with no parent is a window. Taking one out of a layout and
    unparenting it made it a window Qt was free to map, because the hide that
    comes with unparenting is implicit: Qt may show such a widget again on
    its own, and on Wayland it did -- for a millisecond, until `deleteLater`
    ran.

    A millisecond was enough. Qt asks the desktop for an activation token for
    every window it opens, GNOME 50 reads each one as an application starting,
    and an application that is starting is what the spinning cursor means. The
    tokens for windows that died before the compositor answered were never
    cashed in, so the spinner never stopped: one click redrew the sidebar and
    the strip, and eighteen windows were born and buried.
    """

    EXPLICIT = Qt.WidgetAttribute.WA_WState_ExplicitShowHide

    def filled(self):
        """A visible layout with one row in it, which is what a redraw meets."""
        from PySide6.QtWidgets import QVBoxLayout

        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        layout = QVBoxLayout(holder)
        row = QLabel("a row")
        layout.addWidget(row)
        holder.show()
        QApplication.processEvents()
        return layout, row

    def test_what_it_throws_away_is_hidden_on_purpose(self):
        from podlibre.ui.screens import _clear

        layout, row = self.filled()
        _clear(layout)
        # The attribute, not isHidden: unparenting hides it either way. What
        # tells the two apart is whether Qt was told, because only an implicit
        # hide leaves it free to show the widget again.
        self.assertTrue(row.testAttribute(self.EXPLICIT),
                        "a widget taken out of a layout can still be mapped "
                        "as a window of its own")
        self.assertTrue(row.isHidden())

    def test_nothing_is_left_in_the_layout(self):
        from podlibre.ui.screens import _clear

        layout, _row = self.filled()
        _clear(layout)
        self.assertEqual(layout.count(), 0)
