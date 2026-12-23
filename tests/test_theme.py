"""Tests for :mod:`podlibre.ui.theme` — fourteen colours into a stylesheet.

Importing this module pulls in no Qt: a theme is a file and a string, and both
are checked without a display.
"""
import os
import shutil
import sys
from collections import Counter
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import paths
from podlibre.ui import theme as T                       # noqa: E402

SHIPPED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "themes")

MINIMAL = "[theme]\nname = \"Test\"\n[colours]\n" + "\n".join(
    f'{token} = "#010101"' for token in T.TOKENS)


class TestShippedThemes(unittest.TestCase):
    def setUp(self):
        self.themes = T.discover(SHIPPED)

    def test_both_ship(self):
        self.assertEqual(set(self.themes), {"light", "dark"})
        self.assertFalse(self.themes["light"].dark)
        self.assertTrue(self.themes["dark"].dark)

    def test_each_names_every_colour(self):
        for theme in self.themes.values():
            self.assertEqual(set(theme.colours), set(T.TOKENS), theme.id)

    def test_a_stylesheet_comes_out_whole(self):
        for theme in self.themes.values():
            qss = T.stylesheet(theme)
            self.assertNotIn("{c[", qss, "an unformatted placeholder survived")
            self.assertIn(theme["accent"], qss)

    def test_the_strip_has_a_rule_for_sitting_above_the_drawer(self):
        """The handle moves above the panel when the drawer opens, and the
        line it carries moves with it -- which only the sheet can say."""
        for name, theme in self.themes.items():
            self.assertIn('#StatusStrip[above="true"]', T.stylesheet(theme),
                          name)

    def test_the_two_are_genuinely_different(self):
        """A dark theme is not the light one inverted; it is written."""
        light, dark = self.themes["light"], self.themes["dark"]
        self.assertNotEqual(light["accent"], dark["accent"])
        self.assertNotEqual(light["text"], dark["text"])


class TestHowLargeTheTextIs(unittest.TestCase):
    """The interface font's size is a setting, because some readers need it
    larger than the ten points the rest of the design is drawn against.

    Every size in the sheet is a multiple of it. A body font that grows while
    its own headings and captions stay put is not larger text, it is a page
    that has lost its order.
    """

    def setUp(self):
        self.theme = T.discover(SHIPPED)["light"]

    def sizes(self, base=None) -> set:
        """Every size the sheet asks for, in points."""
        import re

        sheet = (T.stylesheet(self.theme) if base is None
                 else T.stylesheet(self.theme, base))
        return {float(said) for said in
                re.findall(r"font-size:\s*([\d.]+)pt", sheet)}

    def test_the_default_is_what_the_design_was_drawn_against(self):
        self.assertEqual(T.BASE_SIZE, 10.0)
        self.assertIn(10.0, self.sizes())

    def test_every_size_in_the_sheet_is_a_multiple_of_the_base(self):
        """Which is also the test that no size was left written down: one
        rule missed and the set would hold a number from another base."""
        for base in (9.0, 10.0, 12.0, 14.0):
            self.assertEqual(self.sizes(base),
                             {round(base * ratio, 1)
                              for ratio in (1.0, 0.9, 0.8, 1.7)}, base)

    def test_the_four_named_sizes_are_in_order(self):
        named = sorted(T.TEXT_SIZES, key=T.TEXT_SIZES.get)
        self.assertEqual(named, ["small", "normal", "large", "larger"])
        self.assertEqual(T.point_size("larger"), 14.0)

    def test_a_name_nobody_knows_is_the_size_everybody_gets(self):
        """A hand-edited settings file is not a reason to have no font."""
        self.assertEqual(T.point_size("enormous"), T.BASE_SIZE)
        self.assertEqual(T.point_size(""), T.BASE_SIZE)


class TestWritingOne(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-theme-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_fourteen_colours_is_a_theme(self):
        theme = T.load(self.write("mine.toml", MINIMAL))
        self.assertEqual(theme.id, "mine")
        self.assertEqual(theme.name, "Test")

    def test_a_missing_colour_is_named(self):
        broken = MINIMAL.replace('accent = "#010101"\n', "")
        with self.assertRaises(T.ThemeError) as caught:
            T.parse(broken, "broken")
        self.assertIn("accent", str(caught.exception))

    def test_a_colour_podlibre_does_not_use_is_refused(self):
        with self.assertRaises(T.ThemeError) as caught:
            T.parse(MINIMAL + '\nsparkle = "#ff00ff"', "extra")
        self.assertIn("sparkle", str(caught.exception))

    def test_american_spelling_works_too(self):
        theme = T.parse(MINIMAL.replace("[colours]", "[colors]"), "us")
        self.assertEqual(len(theme.colours), len(T.TOKENS))

    def test_one_broken_file_does_not_stop_the_others(self):
        self.write("good.toml", MINIMAL)
        self.write("bad.toml", "[theme]\nname = \"Bad\"\n[colours]\nwindow = \"#fff\"")
        found = T.discover(self.tmp)
        self.assertEqual(set(found), {"good"})
        self.assertTrue(T.discover.problems)

    def test_a_users_theme_wins_over_a_shipped_one(self):
        self.write("dark.toml", MINIMAL)
        found = T.discover(SHIPPED, self.tmp)
        self.assertEqual(found["dark"].name, "Test")


if __name__ == "__main__":
    unittest.main()


class TestTheCheckBoxFollowsTheTheme(unittest.TestCase):
    """It paints itself, so it reads colours rather than a stylesheet.

    Qt's default checkbox is a flat square with a hairline tick, which looks
    like neither this application nor the desktop it sits on. Adwaita's fills
    with the accent colour and carries a thick white tick -- and a tick cannot
    come from a stylesheet without an image file, so it is drawn.
    """

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_it_knows_which_theme_is_applied(self):
        from podlibre.ui import theme as theming
        for name, palette in theming.discover(paths.THEMES).items():
            theming.use(palette)
            self.assertEqual(theming.in_force().id, palette.id, name)

    def test_there_is_a_theme_even_before_one_is_applied(self):
        """A widget must never paint with no colours at all."""
        from podlibre.ui import theme as theming
        theming._in_force = None
        self.assertTrue(theming.in_force().colours)

    def test_it_paints_without_raising_in_either_state(self):
        from podlibre.ui import theme as theming
        from podlibre.ui.screens import CheckBox

        for palette in theming.discover(paths.THEMES).values():
            theming.use(palette)
            for checked in (True, False):
                box = CheckBox("Your files")
                box.setChecked(checked)
                box.resize(box.sizeHint())
                box.grab()          # paints; raises if the painting is wrong

    def test_it_leaves_room_for_the_box_and_the_words(self):
        from podlibre.ui.screens import CheckBox
        box = CheckBox("The network")
        hint = box.sizeHint()
        self.assertGreater(hint.width(), CheckBox.BOX + CheckBox.GAP)
        self.assertGreaterEqual(hint.height(), CheckBox.BOX)

    def test_every_colour_it_paints_with_is_a_real_token(self):
        from podlibre.ui.theme import TOKENS
        for token in ("accent", "accent_text", "line", "surface", "text",
                      "text_faint"):
            self.assertIn(token, TOKENS, token)


class TestTheIcons(unittest.TestCase):
    """Every name anything asks for has to come out as a drawing."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_every_step_podlibre_ships_can_draw_its_own_icon(self):
        """The workflow rows draw them now. A step naming an icon nothing
        knows about used to be invisible: nothing drew any of them, and
        eleven of the fourteen names raised when asked."""
        from podlibre import workflow as W
        from podlibre.ui import icons

        for activity in W.BUILTIN_ACTIVITIES:
            self.assertTrue(activity.icon, activity.id)
            drawn = icons.pixmap(activity.icon, "#000000")
            self.assertFalse(drawn.isNull(), activity.icon)

    def test_the_bundled_font_answers_for_them_with_no_desktop_theme(self):
        """Which is what Windows and macOS have: no Adwaita to ask. The font
        ships with Podlibre, so the steps are drawn there too."""
        from PySide6.QtGui import QIcon
        from unittest import mock

        from podlibre import workflow as W
        from podlibre.ui import icons

        with mock.patch.object(QIcon, "fromTheme", return_value=QIcon()):
            for activity in W.BUILTIN_ACTIVITIES:
                self.assertFalse(
                    icons.pixmap(activity.icon, "#000000").isNull(),
                    activity.icon)

    def test_the_bookmark_is_drawn_here_rather_than_borrowed(self):
        """The desktop's own fills its box top to bottom.

        Beside a bookmark's name in the sidebar -- in a column whose other
        marks come from PodcastFont, which draws well inside its box -- it
        was half as tall again as the capital letters it belonged to.
        """
        from podlibre.ui import icons

        self.assertNotIn("bookmark", icons.DESKTOP_NAMES)

    def test_no_mark_in_the_sidebar_is_taller_than_the_words(self):
        """Fifteen pixels is the box; a mark that fills it shouts."""
        from podlibre.ui import icons
        from podlibre.ui.window import Sidebar

        for name in sorted(set(Sidebar.MARKS.values())):
            drawn = icons.pixmap(name, "#000000").toImage()
            rows = [y for y in range(drawn.height())
                    if any(drawn.pixelColor(x, y).alpha() > 20
                           for x in range(drawn.width()))]
            tall = (max(rows) - min(rows) + 1) / drawn.devicePixelRatio()
            self.assertLessEqual(tall, 13, f"{name} is {tall} tall")

    def test_a_name_nothing_can_draw_is_an_error_not_an_empty_space(self):
        from podlibre.ui import icons

        with self.assertRaises(ValueError):
            icons.pixmap("teapot", "#000000")

    def test_the_ones_the_header_uses_are_drawn_without_either_source(self):
        """No icon theme and no font: the painted shapes are what is left,
        and they are what a bare installation draws."""
        from PySide6.QtGui import QIcon
        from unittest import mock

        from podlibre.ui import icons

        with mock.patch.object(QIcon, "fromTheme", return_value=QIcon()), \
                mock.patch.object(icons, "load_podcast_font",
                                  return_value=False):
            for name in ("search", "sidebar", "back", "bookmark", "remove",
                         "expand", "collapse", "ribbon", "assistant",
                         "edit", "link", "folder"):
                self.assertFalse(icons.pixmap(name, "#000000").isNull(), name)

    def test_the_strips_toggle_is_drawn_like_the_sidebars(self):
        """They sit side by side in the header and say the same kind of
        thing: one panel down the side, one across the top.

        The strip's was borrowed from the desktop as a bulleted list, which
        beside a panel reads as a third kind of control altogether -- and no
        desktop has a symbolic name for a strip across the top, so the pair
        has to be drawn in one hand.
        """
        from podlibre.ui import icons

        self.assertNotIn("ribbon", icons.DESKTOP_NAMES)
        boxes = {}
        for name in ("sidebar", "ribbon"):
            drawn = icons._pixmap(name, "#000000", icons.SIZE, 2.0).toImage()
            ink = [(x, y) for y in range(drawn.height())
                   for x in range(drawn.width())
                   if drawn.pixelColor(x, y).alpha() > 20]
            boxes[name] = (min(x for x, _y in ink), min(y for _x, y in ink),
                           max(x for x, _y in ink), max(y for _x, y in ink))
        self.assertEqual(boxes["sidebar"], boxes["ribbon"],
                         "the same panel, drawn in the same box")


class TestTheScrollbarCanBeSeen(unittest.TestCase):
    """It was four pixels of the line colour: on the light theme, near-white
    on white. A list of eight plugins looked like a list of two, because
    nothing on screen said there was more below it."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def bar(self, palette):
        """A real scrollbar, with something to scroll, under *palette*.

        The sheet goes on the scroll area and not on the application: a
        stylesheet set on `QApplication` re-resolves the style of every
        widget alive in the process, and a suite that has built a few
        hundred windows has tens of thousands of them -- 1.4 seconds a call
        by the end. It cascades to the children either way, which is all
        this needs.
        """
        from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

        area = QScrollArea()
        self.addCleanup(area.deleteLater)
        area.setStyleSheet(T.stylesheet(palette))
        area.setWidgetResizable(True)
        body = QWidget()
        body.setAutoFillBackground(True)
        column = QVBoxLayout(body)
        for n in range(30):
            column.addWidget(QLabel(f"row {n}"))
        area.setWidget(body)
        area.resize(300, 120)
        area.show()
        self.addCleanup(area.hide)
        self.app.processEvents()
        self.app.processEvents()
        return area.verticalScrollBar()

    def drawn(self, palette) -> Counter:
        """Every colour the bar is drawn in, as drawn rather than as written
        in the stylesheet."""
        bar = self.bar(palette)
        self.assertGreater(bar.maximum(), 0, "nothing to scroll")
        self.assertTrue(bar.isVisible(), "no scrollbar at all")
        image = bar.grab().toImage()
        return Counter(image.pixelColor(x, y).name()
                       for x in range(image.width())
                       for y in range(image.height()))

    @staticmethod
    def luminance(name: str) -> float:
        """Relative luminance, the way contrast is measured."""
        def channel(value: float) -> float:
            value /= 255
            return (value / 12.92 if value <= 0.03928
                    else ((value + 0.055) / 1.055) ** 2.4)

        red, green, blue = (int(name[at:at + 2], 16) for at in (1, 3, 5))
        return (0.2126 * channel(red) + 0.7152 * channel(green)
                + 0.0722 * channel(blue))

    def contrast(self, one: str, other: str) -> float:
        light, dark = sorted((self.luminance(one), self.luminance(other)),
                             reverse=True)
        return (light + 0.05) / (dark + 0.05)

    def test_the_handle_stands_out_from_the_page_behind_it(self):
        for name, palette in T.discover(SHIPPED).items():
            seen = self.drawn(palette)
            ground = palette.colours["surface"]
            handles = [colour for colour in seen
                       if self.contrast(colour, ground) >= 2.0]
            self.assertTrue(
                handles,
                f"{name}: nothing on the scrollbar stands out from {ground}; "
                f"it drew {[colour for colour, _ in seen.most_common(3)]}")

    def test_and_is_wide_enough_to_take_hold_of(self):
        """Fourteen and not the twelve it was: the handle sat inside a
        four-pixel margin of it, which is a hairline to aim at."""
        self.assertGreaterEqual(
            self.bar(T.discover(SHIPPED)["light"]).width(), 14)


MAGENTA = 0xFFFF00FF


def corner_cut(widget) -> int:
    """How many pixels of the widget's top row it leaves unpainted.

    The measure of a rounded corner: zero is a square one. Drawn on a
    ground nothing else paints, and with the children alone -- `render`
    fills the whole rectangle with the widget's own background first,
    which would hide the corners it does not paint.
    """
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QImage, QRegion
    from PySide6.QtWidgets import QWidget

    image = QImage(widget.size(), QImage.Format.Format_ARGB32)
    image.fill(MAGENTA)
    widget.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    cut = 0
    while cut < image.width() and image.pixel(cut, 0) == MAGENTA:
        cut += 1
    return cut


class TestThePromptIsRound(unittest.TestCase):
    """The field in the middle of the header is a pill, and was a rectangle.

    Qt draws no rounding whatever when the radius is more than half the box,
    so `border-radius: 15px` on a field 28 high gave square corners -- the
    rule looked generous and drew nothing. The sheet pins the height for
    that reason, and this is the check that the two stay in step.
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def field(self, palette):
        """The Prompt, drawn under *palette*.

        A bare line edit by that name: the shape is the stylesheet's doing
        and not the widget's, so this needs none of the window.
        """
        from PySide6.QtWidgets import QLineEdit

        prompt = QLineEdit()
        self.addCleanup(prompt.deleteLater)
        prompt.setObjectName("Prompt")
        prompt.setStyleSheet(T.stylesheet(palette))
        prompt.resize(240, prompt.sizeHint().height())
        return prompt

    def test_its_corners_are_cut_away(self):
        for name, palette in T.discover(SHIPPED).items():
            # Half of a box 32 high is a radius of 16, which leaves about
            # eleven pixels of the top row unpainted. Eight is "round",
            # with room for a hair of antialiasing either way.
            self.assertGreaterEqual(
                corner_cut(self.field(palette)), 8,
                f"{name}: the top of the field runs to its corner")

    def test_and_its_sides_do_not_move(self):
        """The cut is the corner only: a pill is still a field, and the
        text in it sits on a straight edge."""
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QImage, QRegion
        from PySide6.QtWidgets import QWidget

        for name, palette in T.discover(SHIPPED).items():
            prompt = self.field(palette)
            image = QImage(prompt.size(), QImage.Format.Format_ARGB32)
            image.fill(MAGENTA)
            prompt.render(image, QPoint(), QRegion(),
                          QWidget.RenderFlag.DrawChildren)
            self.assertNotEqual(image.pixel(0, image.height() // 2), MAGENTA,
                                f"{name}: the left edge is not drawn")


class TestTheWindowButtonsAreCircles(unittest.TestCase):
    """Minimise, maximise and close, the way the desktop draws them.

    They were rounded squares: `#HeaderBar QPushButton` is a more specific
    selector than `#WindowButton`, so the header's eight-pixel radius and
    its minimum width both won, and the buttons came out 38 wide.
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def button(self, palette):
        """One of the three, in a header, under *palette*."""
        from PySide6.QtWidgets import QPushButton, QWidget

        header = QWidget()
        self.addCleanup(header.deleteLater)
        header.setObjectName("HeaderBar")
        header.setStyleSheet(T.stylesheet(palette))
        button = QPushButton(header)
        button.setObjectName("WindowButton")
        button.setFixedSize(28, 28)
        button.show()
        self.addCleanup(button.hide)
        self.app.processEvents()
        return button

    def test_they_are_as_round_as_they_are_wide(self):
        for name, palette in T.discover(SHIPPED).items():
            button = self.button(palette)
            # Asked of the button on screen and not of its size hint: the
            # stylesheet's minimum width is applied to the one and not the
            # other, and it is the one on screen that is the wrong shape.
            self.assertEqual(button.width(), button.height(),
                             f"{name}: the header's minimum width widened it")
            # A radius of half a box 28 wide cuts about eight pixels off the
            # top row; a rounded square of radius eight cuts three.
            self.assertGreaterEqual(corner_cut(button), 6, name)

    def test_and_they_are_not_the_colour_of_the_bar_they_sit_on(self):
        """A circle the colour of its ground is not a circle."""
        for name, palette in T.discover(SHIPPED).items():
            self.assertNotEqual(palette.colours["window"],
                                palette.colours["header"], name)


class TestWhatColourAnIconIsDrawnIn(unittest.TestCase):
    """One answer for the whole application.

    Every screen used to choose for itself, at the moment it was built -- so
    every icon went on being drawn in the colour of the theme that was in
    force when its screen was made.
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.themes = T.discover(SHIPPED)
        T.use(self.themes["light"])
        self.addCleanup(T.use, self.themes["light"])

    def button(self, variant: str = ""):
        from PySide6.QtWidgets import QPushButton

        button = QPushButton("Publish")
        button.setProperty("variant", variant)
        self.addCleanup(button.deleteLater)
        return button

    def drawn(self, button):
        from PySide6.QtCore import QSize

        return button.icon().pixmap(QSize(15, 15)).toImage()

    def test_an_ordinary_button_takes_the_text_colour(self):
        from podlibre.ui import icons

        self.assertEqual(icons.ink(self.button()),
                         self.themes["light"].colours["text"])

    def test_a_primary_one_takes_the_colour_of_text_on_the_accent(self):
        """Its ground is the accent, on which the ordinary ink is close to
        invisible."""
        from podlibre.ui import icons

        self.assertEqual(icons.ink(self.button("primary")),
                         self.themes["light"].colours["accent_text"])

    def test_a_caller_can_name_the_colour_it_wants(self):
        from podlibre.ui import icons

        self.assertEqual(icons.ink(self.button(), "text_dim"),
                         self.themes["light"].colours["text_dim"])

    def test_a_disabled_button_is_handed_a_faint_icon_of_its_own(self):
        """So it greys itself, and in the theme's own faint ink.

        Qt will invent one when the icon offers none -- the normal pixmap
        washed out -- but an icon built from a single pixmap offers one for
        every state, so nothing was invented and a switched-off button was
        drawn at full strength. The pixmap is handed over instead, and the
        icon is asked here whether it has one.
        """
        from PySide6.QtGui import QIcon

        from podlibre.ui import icons

        button = self.button()
        icons.apply(button, "plus")
        self.assertTrue(button.icon().availableSizes(QIcon.Mode.Disabled),
                        "the icon has no pixmap of its own for being off")

    def test_a_theme_change_redraws_them(self):
        from PySide6.QtWidgets import QWidget

        from podlibre.ui import icons

        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        button = self.button()
        button.setParent(holder)
        icons.apply(button, "plus")
        light = self.drawn(button)

        T.use(self.themes["dark"])
        icons.repaint(holder)
        self.assertNotEqual(self.drawn(button), light,
                            "the icon stayed in the old theme's ink")

    def test_and_keeps_the_colour_the_caller_asked_for(self):
        """A mark drawn in the dim ink stays dim; it is the dim ink that
        changed."""
        from podlibre.ui import icons

        button = self.button()
        icons.apply(button, "plus", "text_dim")
        T.use(self.themes["dark"])
        icons.repaint(button)
        self.assertEqual(button.property("icon_token"), "text_dim")

    def test_a_label_takes_a_pixmap_rather_than_an_icon(self):
        """A step's mark in the workflow is a label and nothing else."""
        from PySide6.QtWidgets import QLabel

        from podlibre.ui import icons

        label = QLabel()
        self.addCleanup(label.deleteLater)
        icons.apply(label, "wave", "text_dim")
        self.assertFalse(label.pixmap().isNull())


class TestPodlibresOwnMark(unittest.TestCase):
    """The squid, as an icon.

    It used to come from a glyph in PodcastFont -- somebody else's drawing
    of this project's mark, at whatever that font had. It is the project's
    own file now: one path, no colour of its own, filled with the ink the
    caller asks for like every other icon here.
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def drawn(self, colour: str = "#ff0066"):
        from podlibre.ui import icons

        return icons.pixmap(icons.MARK, colour, 32, 2.0)

    def test_there_is_a_mark_to_draw(self):
        from podlibre import paths

        self.assertTrue(os.path.isfile(paths.MARK))
        self.assertFalse(self.drawn().isNull())

    def test_it_is_drawn_in_the_ink_it_is_asked_for(self):
        """What makes it sit in a row of symbolic icons rather than look
        pasted in: the shape is the mask and the colour is the ink."""
        image = self.drawn("#ff0066").toImage()
        inked = {image.pixelColor(x, y).name()
                 for y in range(image.height()) for x in range(image.width())
                 if image.pixelColor(x, y).alpha() > 250}
        self.assertEqual(inked, {"#ff0066"})

    def test_and_from_the_projects_own_file_rather_than_the_desktops(self):
        """Windows and macOS have no icon theme to ask, and no desktop has
        an icon for this squid in any case."""
        from unittest import mock

        from PySide6.QtGui import QIcon

        with mock.patch.object(QIcon, "fromTheme", return_value=QIcon()):
            self.assertFalse(self.drawn().isNull())

    def test_a_build_that_forgot_it_draws_nothing_rather_than_breaking(self):
        from unittest import mock

        from podlibre import paths
        from podlibre.ui import icons

        with mock.patch.object(paths, "MARK", "/nowhere/bw-ico.svg"):
            self.assertTrue(icons.mark("#ff0066").isNull())


class TestTheLogo(unittest.TestCase):
    """Drawn from the vector at whatever size it is wanted, like the icon."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_it_is_drawn_at_the_height_it_is_asked_for(self):
        from podlibre.ui import icons

        pixmap = icons.logo(120)
        self.assertEqual(pixmap.height(), 120)
        self.assertLess(pixmap.width(), pixmap.height(),
                        "the logo is taller than it is wide")

    def test_a_bigger_one_is_rendered_rather_than_scaled(self):
        """A mark resampled from one raster is mud at every other size."""
        from podlibre.ui import icons

        self.assertEqual(icons.logo(240).height(), 240)

    def test_a_build_that_forgot_to_bundle_it_draws_nothing(self):
        """Rather than a broken-image box on the welcome page."""
        from unittest import mock

        from podlibre import paths
        from podlibre.ui import icons

        with mock.patch.object(paths, "LOGO", "/nowhere/ondine.svg"):
            self.assertTrue(icons.logo(120).isNull())


class TestWhatDropsDown(unittest.TestCase):
    """A menu is a surface of Podlibre's, not one of the platform's.

    Left unstyled, Qt draws a menu and a choice field's list from the palette
    the application starts with -- which is the desktop's, and light whatever
    the theme says. The dark theme dropped a white box with its own pale text
    on it, which is text you cannot read.
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_a_menu_is_drawn_in_the_themes_own_ground(self):
        from PySide6.QtWidgets import QMenu

        for name, theme in T.discover(SHIPPED).items():
            menu = QMenu()
            self.addCleanup(menu.deleteLater)
            # On the menu rather than on the application: a sheet set on
            # `QApplication` re-resolves every widget alive in the process.
            menu.setStyleSheet(T.stylesheet(theme))
            menu.addAction("Edit this workflow…")
            menu.addAction("Log")
            menu.show()
            self.addCleanup(menu.hide)
            self.app.processEvents()
            image = menu.grab().toImage()
            # Above the first row, which is the menu's own padding: a pixel
            # in the middle of it would be over a word.
            drawn = image.pixelColor(image.width() // 2, 3).name()
            self.assertEqual(drawn, theme["surface"], name)

    def test_and_so_is_the_list_a_choice_field_drops(self):
        from PySide6.QtWidgets import QComboBox

        for name, theme in T.discover(SHIPPED).items():
            box = self.dropped(theme)
            image = box.view().window().grab().toImage()
            # The list's own padding, above the first row.
            drawn = image.pixelColor(image.width() // 2, 3).name()
            box.hidePopup()
            self.assertEqual(drawn, theme["surface"], name)

    def test_and_so_is_the_list_of_names_under_a_tag_field(self):
        """Light words on the white the system gives an unstyled list is
        what the categories were in the dark theme."""
        from podlibre.ui.fields_editor import TagField

        for name, theme in T.discover(SHIPPED).items():
            field = TagField(("Arts", "Business", "Comedy"))
            self.addCleanup(field.deleteLater)
            listed = field._line.completer().popup()
            # On the list for the reason given for the menu above.
            listed.setStyleSheet(T.stylesheet(theme))
            listed.resize(220, 120)
            listed.show()
            self.addCleanup(listed.hide)
            self.app.processEvents()
            image = listed.grab().toImage()
            drawn = image.pixelColor(image.width() // 2, 3).name()
            listed.hide()
            self.assertEqual(drawn, theme["surface"], name)

    def test_and_it_is_a_list_rather_than_a_menu(self):
        """A hundred and ten podcast categories as a menu are a column
        eight hundred pixels tall, scrolled by a two-pixel arrow at either
        end. As a list they are a box with a scrollbar."""
        from podlibre.fields import APPLE_CATEGORIES

        theme = T.discover(SHIPPED)["light"]
        box = self.dropped(theme, APPLE_CATEGORIES)
        dropped = box.view().window().height()
        box.hidePopup()
        self.assertLess(dropped, 400,
                        f"{len(APPLE_CATEGORIES)} categories dropped "
                        f"{dropped} pixels of list")

    def dropped(self, theme, words=("Not set", "Arts", "Business", "Comedy")):
        """A choice field with its list open, under *theme*."""
        from PySide6.QtWidgets import QComboBox

        box = QComboBox()
        self.addCleanup(box.deleteLater)
        box.setStyleSheet(T.stylesheet(theme))
        for word in words:
            box.addItem(word)
        box.resize(220, 32)
        box.show()
        self.addCleanup(box.hide)
        self.app.processEvents()
        box.showPopup()
        for _ in range(3):
            self.app.processEvents()
        return box
