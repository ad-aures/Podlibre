"""The controls and instruments the audio page is built from.

They are painted by hand, so nothing but a test notices when one stops
behaving like the widget it stands for: a dial has to be turned with the
keyboard as well as the mouse, stay on the steps its filter takes and
inside its range, and say that it moved only when somebody moved it. An
instrument has to draw in every state it can be in -- empty, at rest,
fed -- in both themes, because a paint routine that raises does so thirty
times a second.
"""
import math
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (QEvent, QPoint, QPointF, QSize,   # noqa: E402
                            Qt)
from PySide6.QtGui import QKeyEvent, QMouseEvent              # noqa: E402
from PySide6.QtTest import QTest                              # noqa: E402
from PySide6.QtWidgets import QApplication                    # noqa: E402

from audio_filters import chain                               # noqa: E402
from audio_filters.dials import (Control, Dial, Lamp, Module,  # noqa: E402
                                 Power, Rewind, Transport, blend, ink)
from audio_filters.scopes import (Bridge, Curve, Figures,     # noqa: E402
                                  Spectrum, Wave, formatted)
from podlibre import paths                                    # noqa: E402
from podlibre.ui import theme                                 # noqa: E402

LINEAR = chain.BY_ID["compress"].knobs[0]        # threshold: -60…0 by 1
LOG = chain.BY_ID["compress"].knobs[1]           # ratio: 1…20 by 0.5


class WidgetTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def heard(self, signal) -> list:
        """Everything *signal* says from now on."""
        said = []
        signal.connect(lambda *args: said.append(args[0] if args else None))
        return said

    def press(self, widget, key) -> None:
        widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key,
                                       Qt.KeyboardModifier.NoModifier))

    def drawn(self, widget) -> None:
        """Paint it, for real. A paint routine that raises does not fail a
        test by itself: Qt prints the traceback and carries on."""
        size = widget.sizeHint().expandedTo(widget.minimumSize())
        if size.isEmpty():
            size = QSize(200, 120)      # a panel is as big as what is in it
        widget.resize(size)
        image = widget.grab().toImage()
        self.assertFalse(image.isNull())
        return image


class TestTurningADial(WidgetTestCase):
    def test_it_starts_where_its_filter_starts(self):
        self.assertEqual(Dial(LINEAR).value(), LINEAR.default)

    def test_the_two_ends_of_the_travel_are_the_two_ends_of_the_range(self):
        for knob in (LINEAR, LOG):
            dial = Dial(knob)
            self.assertAlmostEqual(dial.at(0.0), knob.low)
            self.assertAlmostEqual(dial.at(1.0), knob.high)
            self.assertAlmostEqual(dial.fraction(knob.low), 0.0)
            self.assertAlmostEqual(dial.fraction(knob.high), 1.0)

    def test_a_ratio_is_spread_by_ratio(self):
        """Half the travel of 1…20 is their geometric middle: the first
        half of a compressor's ratio is where all the choosing is done."""
        dial = Dial(LOG)
        self.assertAlmostEqual(dial.at(0.5), math.sqrt(20.0), places=6)
        self.assertLess(dial.at(0.5), 10.5)

    def test_set_from_outside_it_moves_and_says_nothing(self):
        """The page filling itself in is not somebody turning the dial,
        and must not be written back as if it were."""
        dial = Dial(LINEAR)
        moved, settled = self.heard(dial.moved), self.heard(dial.settled)
        dial.setValue(-30.0)
        self.assertEqual(dial.value(), -30.0)
        self.assertEqual((moved, settled), ([], []))

    def test_it_stays_on_the_steps_its_filter_takes(self):
        dial = Dial(LOG)
        dial.setValue(3.26)
        self.assertEqual(dial.value(), 3.5)

    def test_and_inside_its_range(self):
        dial = Dial(LINEAR)
        dial.setValue(40.0)
        self.assertEqual(dial.value(), 0.0)
        dial.setValue(-400.0)
        self.assertEqual(dial.value(), -60.0)

    def test_an_arrow_is_one_step(self):
        dial = Dial(LINEAR)
        moved = self.heard(dial.moved)
        self.press(dial, Qt.Key.Key_Up)
        self.press(dial, Qt.Key.Key_Left)
        self.press(dial, Qt.Key.Key_Left)
        self.assertEqual(moved, [-17.0, -18.0, -19.0])

    def test_a_page_key_is_ten(self):
        dial = Dial(LINEAR)
        self.press(dial, Qt.Key.Key_PageDown)
        self.assertEqual(dial.value(), -28.0)

    def test_home_and_end_are_the_ends(self):
        dial = Dial(LINEAR)
        self.press(dial, Qt.Key.Key_Home)
        self.assertEqual(dial.value(), -60.0)
        self.press(dial, Qt.Key.Key_End)
        self.assertEqual(dial.value(), 0.0)

    def test_an_arrow_always_moves_a_geometric_dial(self):
        """At the bottom of one, a fiftieth of the travel is less than a
        step, and a key that does nothing reads as a broken control."""
        dial = Dial(LOG)
        dial.setValue(LOG.low)
        self.press(dial, Qt.Key.Key_Up)
        self.assertEqual(dial.value(), LOG.low + LOG.step)

    def test_at_the_end_of_its_travel_it_says_nothing(self):
        dial = Dial(LINEAR)
        dial.setValue(0.0)
        moved = self.heard(dial.moved)
        self.press(dial, Qt.Key.Key_Up)
        self.assertEqual(moved, [])

    def test_a_key_it_has_no_use_for_is_left_for_the_page(self):
        """Tab has to go on to the next control."""
        dial = Dial(LINEAR)
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A,
                          Qt.KeyboardModifier.NoModifier)
        event.accept()
        dial.keyPressEvent(event)
        self.assertFalse(event.isAccepted())

    def test_it_can_be_reached_with_the_keyboard(self):
        self.assertEqual(Dial(LINEAR).focusPolicy(),
                         Qt.FocusPolicy.StrongFocus)

    def drag(self, dial, by: int, modifiers=Qt.KeyboardModifier.NoModifier):
        """Press in the middle, move *by* pixels up, and let go."""
        def event(kind, y, button, buttons):
            return QMouseEvent(kind, QPointF(10, y), QPointF(10, y),
                               button, buttons, modifiers)

        dial.mousePressEvent(event(QEvent.Type.MouseButtonPress, 100,
                                   Qt.MouseButton.LeftButton,
                                   Qt.MouseButton.LeftButton))
        dial.mouseMoveEvent(event(QEvent.Type.MouseMove, 100 - by,
                                  Qt.MouseButton.NoButton,
                                  Qt.MouseButton.LeftButton))
        dial.mouseReleaseEvent(event(QEvent.Type.MouseButtonRelease,
                                     100 - by, Qt.MouseButton.LeftButton,
                                     Qt.MouseButton.NoButton))

    def test_dragging_up_turns_it_up_and_letting_go_says_so_once(self):
        dial = Dial(LINEAR)
        moved, settled = self.heard(dial.moved), self.heard(dial.settled)
        self.drag(dial, Dial.TRAVEL // 4)
        self.assertEqual(dial.value(), -3.0)       # a quarter of sixty up
        self.assertEqual(moved, [-3.0])
        self.assertEqual(len(settled), 1)

    def test_dragging_down_turns_it_down(self):
        dial = Dial(LINEAR)
        self.drag(dial, -Dial.TRAVEL // 4)
        self.assertEqual(dial.value(), -33.0)

    def test_with_shift_held_the_same_drag_goes_a_fifth_as_far(self):
        dial = Dial(LINEAR)
        self.drag(dial, Dial.TRAVEL // 4, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(dial.value(), -15.0)

    def test_a_double_click_puts_it_back_where_it_started(self):
        dial = Dial(LINEAR)
        dial.setValue(-40.0)
        moved, settled = self.heard(dial.moved), self.heard(dial.settled)
        QTest.mouseDClick(dial, Qt.MouseButton.LeftButton,
                          pos=QPoint(10, 10))
        self.assertEqual(dial.value(), LINEAR.default)
        self.assertEqual(moved[-1], LINEAR.default)
        self.assertGreaterEqual(len(settled), 1)

    def test_it_draws_at_either_end_lit_and_unlit(self):
        for knob in (LINEAR, LOG):
            dial = Dial(knob)
            for value in (knob.low, knob.default, knob.high):
                dial.setValue(value)
                for on in (True, False):
                    dial.setEnabled(on)
                    self.drawn(dial)

    def test_a_smaller_dial_stands_in_a_slot_as_tall_as_its_neighbours(self):
        """So the words above the two and the figures below stay level."""
        self.assertEqual(Dial(LINEAR, 42, tall=52).sizeHint().height(),
                         Dial(LINEAR, 52).sizeHint().height())


class TestADialWithItsFigure(WidgetTestCase):
    def test_the_figure_carries_the_unit(self):
        control = Control(LINEAR)
        self.assertTrue(control.box.text().endswith("dBFS"))

    def test_turning_the_dial_changes_the_figure(self):
        control = Control(LINEAR)
        moved = self.heard(control.moved)
        self.press(control.dial, Qt.Key.Key_Up)
        self.assertEqual(control.box.value(), -17.0)
        self.assertEqual(control.value(), -17.0)
        self.assertEqual(moved, [-17.0])

    def test_typing_a_figure_turns_the_dial(self):
        control = Control(LINEAR)
        moved, settled = self.heard(control.moved), self.heard(control.settled)
        control.box.setValue(-24.0)
        control.box.editingFinished.emit()
        self.assertEqual(control.dial.value(), -24.0)
        self.assertEqual(moved, [-24.0])
        self.assertEqual(len(settled), 1)

    def test_letting_go_of_the_dial_is_passed_on(self):
        control = Control(LINEAR)
        settled = self.heard(control.settled)
        control.dial.settled.emit()
        self.assertEqual(len(settled), 1)

    def test_set_from_outside_both_move_and_neither_speaks(self):
        control = Control(LINEAR)
        moved, settled = self.heard(control.moved), self.heard(control.settled)
        control.setValue(-42.0)
        self.assertEqual((control.dial.value(), control.box.value()),
                         (-42.0, -42.0))
        self.assertEqual((moved, settled), ([], []))

    def test_a_figure_typed_out_of_range_is_brought_into_it(self):
        control = Control(LINEAR)
        control.box.setValue(999.0)
        self.assertEqual(control.box.value(), LINEAR.high)

    def test_switched_off_neither_part_takes_a_number(self):
        control = Control(LINEAR)
        control.setEnabled(False)
        self.assertFalse(control.dial.isEnabled())
        self.assertFalse(control.box.isEnabled())

    def test_the_figure_is_wide_enough_for_the_longest_it_can_say(self):
        for one in chain.FILTERS:
            for knob in one.knobs:
                control = Control(knob)
                control.fit()
                metrics = control.box.fontMetrics()
                for value in (knob.low, knob.high):
                    text = control.box.textFromValue(value) + knob.suffix
                    self.assertGreaterEqual(
                        control.box.width(),
                        metrics.horizontalAdvance(text), (one.id, knob.key))


class TestTheSwitches(WidgetTestCase):
    def test_a_power_switch_is_on_or_off_and_says_when_it_changes(self):
        switch = Power("Compress")
        toggled = self.heard(switch.toggled)
        switch.click()
        switch.click()
        self.assertEqual(toggled, [True, False])

    def test_it_is_wide_enough_for_its_name(self):
        short, long = Power("EQ"), Power("Normalise loudness")
        self.assertGreater(long.sizeHint().width(), short.sizeHint().width())

    def test_it_says_in_a_word_whether_it_is_on(self):
        """A lamp alone asks you to know what lit looks like here."""
        switch = Power("Compress")
        switch.set_words("On", "Off")
        self.assertEqual(switch.word(), "Off")
        switch.setChecked(True)
        self.assertEqual(switch.word(), "On")

    def test_the_word_is_drawn_and_changes_what_is_drawn(self):
        switch = Power("Compress")
        switch.resize(switch.sizeHint())
        bare = self.drawn(switch)
        switch.set_words("On", "Off")
        switch.resize(switch.sizeHint())
        off = self.drawn(switch)
        switch.setChecked(True)
        on = self.drawn(switch)
        self.assertNotEqual(off, bare)
        self.assertNotEqual(on, off)

    def test_switching_does_not_change_its_size(self):
        """Or turning one filter off would move the three beside it."""
        switch = Power("EQ")
        switch.set_words("Activo", "Apagado")
        off = switch.sizeHint()
        switch.setChecked(True)
        self.assertEqual(switch.sizeHint(), off)

    def test_it_is_wide_enough_for_a_word_longer_than_its_name(self):
        short = Power("EQ")
        short.set_words("On", "Off")
        long = Power("EQ")
        long.set_words("Switched on", "Switched off")
        self.assertGreater(long.sizeHint().width(), short.sizeHint().width())

    def test_a_panel_that_is_out_does_not_look_like_one_that_is_in(self):
        panel = Module()
        panel.resize(200, 120)
        lit = self.drawn(panel)
        panel.set_lit(False)
        self.assertNotEqual(self.drawn(panel), lit)

    def test_the_bypass_lamp_is_a_switch_too(self):
        lamp = Lamp("Bypass")
        self.assertTrue(lamp.isCheckable())
        lamp.click()
        self.assertTrue(lamp.isChecked())

    def test_the_play_button_knows_three_states(self):
        button = Transport()
        for playing, busy in ((False, False), (True, False), (False, True)):
            button.show_as(playing, busy)
            self.assertEqual((button.playing, button.busy), (playing, busy))
            self.drawn(button)

    def test_everything_draws_on_and_off_in_both_themes(self):
        themes = theme.discover(paths.THEMES)
        before = theme.in_force()
        self.addCleanup(theme.use, before)
        for name in ("light", "dark"):
            theme.use(themes[name])
            for widget in (Power("Noise"), Lamp("Bypass"), Module()):
                for on in (True, False):
                    if isinstance(widget, Module):
                        widget.set_lit(on)
                    else:
                        widget.setChecked(on)
                    self.drawn(widget)


class TestColours(WidgetTestCase):
    def test_ink_is_the_themes_colour_with_the_alpha_asked_for(self):
        self.assertEqual(ink("accent").name(),
                         theme.palette(theme.in_force())["accent"].lower())
        self.assertEqual(ink("accent", 80).alpha(), 80)

    def test_a_blend_is_between_the_two(self):
        self.assertEqual(blend("text", "window", 1.0).name(),
                         ink("text").name())
        self.assertEqual(blend("text", "window", 0.0).name(),
                         ink("window").name())
        half = blend("text", "window", 0.5)
        low, high = sorted((ink("text").red(), ink("window").red()))
        self.assertTrue(low <= half.red() <= high)


class TestWritingAFigure(unittest.TestCase):
    def test_nothing_measured_is_a_dash_and_not_a_zero(self):
        self.assertEqual(formatted(None), "–")

    def test_a_negative_number_gets_a_minus_as_wide_as_a_figure(self):
        self.assertTrue(formatted(-16.04).startswith("−"))
        self.assertNotIn("-", formatted(-16.04))

    def test_it_is_rounded_to_what_can_be_heard(self):
        self.assertEqual(len(formatted(-16.04)), len("−16.0"))
        self.assertEqual(formatted(-16.04)[-1], "0")
        self.assertEqual(formatted(3.0, 0), "3")


class TestChoosingAPartOfTheWave(WidgetTestCase):
    """Dragging keeps to one part of the passage; the cross, Escape or a
    click elsewhere lets go of it."""

    def wave(self) -> Wave:
        """One that is 400 across inside its margins: a pixel is a 400th."""
        wave = Wave()
        wave.resize(416, 58)
        wave.rest(([-0.5] * 400, [0.5] * 400), ([-0.5] * 400, [0.5] * 400))
        return wave

    def drag(self, wave, start: int, end: int) -> None:
        QTest.mousePress(wave, Qt.MouseButton.LeftButton,
                         pos=QPoint(start, 30))
        QTest.mouseMove(wave, QPoint((start + end) // 2, 30))
        QTest.mouseMove(wave, QPoint(end, 30))
        QTest.mouseRelease(wave, Qt.MouseButton.LeftButton,
                           pos=QPoint(end, 30))

    def test_dragging_chooses_the_part_between(self):
        wave = self.wave()
        chosen, sought = self.heard(wave.chosen), self.heard(wave.sought)
        self.drag(wave, 108, 308)
        self.assertEqual(len(chosen), 1)
        self.assertAlmostEqual(chosen[0][0], 0.25, delta=0.01)
        self.assertAlmostEqual(chosen[0][1], 0.75, delta=0.01)
        self.assertEqual(wave.selection, chosen[0])
        self.assertEqual(sought, [])            # a drag is not a click

    def test_from_either_end(self):
        wave = self.wave()
        self.drag(wave, 308, 108)
        self.assertAlmostEqual(wave.selection[0], 0.25, delta=0.01)
        self.assertAlmostEqual(wave.selection[1], 0.75, delta=0.01)

    def test_past_the_edge_it_stops_at_the_edge(self):
        wave = self.wave()
        self.drag(wave, 208, 415)
        self.assertEqual(wave.selection[1], 1.0)

    def test_an_unsteady_click_is_still_a_click(self):
        wave = self.wave()
        sought = self.heard(wave.sought)
        self.drag(wave, 208, 210)
        self.assertIsNone(wave.selection)
        self.assertAlmostEqual(sought[0], 0.5, delta=0.01)

    def test_a_click_inside_the_part_is_heard_from_there(self):
        wave = self.wave()
        self.drag(wave, 108, 308)
        sought = self.heard(wave.sought)
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton,
                         pos=QPoint(208, 30))
        self.assertIsNotNone(wave.selection)
        self.assertAlmostEqual(sought[0], 0.5, delta=0.01)

    def test_a_click_outside_it_lets_go_of_it(self):
        wave = self.wave()
        self.drag(wave, 108, 308)
        chosen, sought = self.heard(wave.chosen), self.heard(wave.sought)
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton,
                         pos=QPoint(368, 30))
        self.assertIsNone(wave.selection)
        self.assertEqual(chosen, [None])
        self.assertAlmostEqual(sought[0], 0.9, delta=0.01)

    def test_the_cross_lets_go_of_it_and_is_not_a_click_on_the_wave(self):
        wave = self.wave()
        self.drag(wave, 108, 308)
        chosen, sought = self.heard(wave.chosen), self.heard(wave.sought)
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton,
                         pos=wave.cross().center().toPoint())
        self.assertIsNone(wave.selection)
        self.assertEqual(chosen, [None])
        self.assertEqual(sought, [])

    def test_the_cross_is_in_the_corner_of_the_part(self):
        wave = self.wave()
        self.assertIsNone(wave.cross())
        self.drag(wave, 108, 308)
        cross = wave.cross()
        self.assertGreater(cross.left(), 108)
        self.assertLess(cross.right(), 308)

    def test_beside_a_part_too_narrow_to_hold_it_and_still_in_sight(self):
        wave = self.wave()
        self.drag(wave, 200, 212)
        self.assertGreaterEqual(wave.cross().left(), 212)
        self.drag(wave, 396, 408)                 # against the right edge
        self.assertLessEqual(wave.cross().right(), wave.width())

    def test_escape_lets_go_of_it(self):
        wave = self.wave()
        self.drag(wave, 108, 308)
        chosen = self.heard(wave.chosen)
        self.press(wave, Qt.Key.Key_Escape)
        self.assertIsNone(wave.selection)
        self.assertEqual(chosen, [None])

    def test_with_nothing_chosen_escape_is_left_to_whoever_wants_it(self):
        wave = self.wave()
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                          Qt.KeyboardModifier.NoModifier)
        wave.keyPressEvent(event)
        self.assertFalse(event.isAccepted())

    def test_clearing_the_wave_lets_go_of_it_too(self):
        wave = self.wave()
        self.drag(wave, 108, 308)
        chosen = self.heard(wave.chosen)
        wave.clear()
        self.assertIsNone(wave.selection)
        self.assertEqual(chosen, [None])

    def test_a_part_can_be_given_and_is_put_in_order_inside_the_wave(self):
        wave = self.wave()
        wave.select((0.9, -0.5))
        self.assertEqual(wave.selection, (0.0, 0.9))
        wave.select((0.4, 0.4))                   # nothing is not a part
        self.assertIsNone(wave.selection)

    def test_saying_the_same_part_twice_is_said_once(self):
        wave = self.wave()
        chosen = self.heard(wave.chosen)
        wave.select((0.2, 0.6))
        wave.select((0.2, 0.6))
        self.assertEqual(len(chosen), 1)

    def test_with_nothing_rendered_there_is_nothing_to_choose(self):
        wave = Wave()
        wave.resize(416, 58)
        self.drag(wave, 108, 308)
        self.assertIsNone(wave.selection)

    def test_it_draws_chosen_and_while_choosing_in_both_themes(self):
        themes = theme.discover(paths.THEMES)
        before = theme.in_force()
        self.addCleanup(theme.use, before)
        for name in ("light", "dark"):
            theme.use(themes[name])
            wave = self.wave()
            plain = wave.grab().toImage()
            QTest.mousePress(wave, Qt.MouseButton.LeftButton,
                             pos=QPoint(108, 30))
            QTest.mouseMove(wave, QPoint(308, 30))
            choosing = wave.grab().toImage()
            QTest.mouseRelease(wave, Qt.MouseButton.LeftButton,
                               pos=QPoint(308, 30))
            chosen = wave.grab().toImage()
            self.assertNotEqual(choosing, plain)
            self.assertNotEqual(chosen, choosing)     # the cross

    def test_the_button_back_to_the_start_draws_and_says_it_was_pressed(self):
        button = Rewind()
        pressed = self.heard(button.clicked)
        self.drawn(button)
        button.setEnabled(False)
        self.drawn(button)
        button.setEnabled(True)
        button.click()
        self.assertEqual(len(pressed), 1)


class TestTheInstruments(WidgetTestCase):
    CENTRES = [20.0 * 1000 ** (index / 75) for index in range(76)]

    def levels(self, base: float) -> list:
        return [base + 10 * math.sin(index / 5) for index in range(76)]

    def test_each_draws_before_there_is_anything_to_show(self):
        for scope in (Spectrum(), Bridge(), Figures(), Wave(), Curve()):
            self.drawn(scope)

    def test_the_spectrum_draws_at_rest_fed_and_cleared(self):
        scope = Spectrum()
        scope.words = {"before": "Before", "after": "After", "empty": "…"}
        scope.rest(self.CENTRES, self.levels(-60), self.levels(-40))
        self.drawn(scope)
        for _frame in range(3):
            scope.feed(self.levels(-50), self.levels(-30))
        self.drawn(scope)
        scope.clear()
        self.drawn(scope)

    def test_a_spectrum_falls_back_slowly_and_rises_at_once(self):
        """Peaks that vanish in one frame cannot be read."""
        scope = Spectrum()
        scope.rest(self.CENTRES, [-80.0] * 76, [-80.0] * 76)
        scope.feed([-20.0] * 76, [-20.0] * 76)
        self.assertEqual(scope._after[0], -20.0)
        scope.feed([-80.0] * 76, [-80.0] * 76)
        self.assertGreater(scope._after[0], -80.0)
        self.assertLess(scope._after[0], -20.0)

    def test_the_meters_draw_fed_settling_and_cleared(self):
        bridge = Bridge()
        bridge.target = -16.0
        bridge.integrated = -16.2
        bridge.peaks = (-8.0, -1.0)
        bridge.feed([-12.0, -14.0], [-20.0, -22.0], [-3.0, -4.0],
                    [-14.0, -15.0], -4.5, -17.0)
        self.drawn(bridge)
        bridge.settle()
        self.drawn(bridge)
        bridge.clear()
        self.drawn(bridge)

    def test_the_meters_take_one_channel_as_well_as_two(self):
        bridge = Bridge()
        bridge.feed([-12.0], [-20.0], [-3.0], [-14.0], None, -17.0)
        self.drawn(bridge)

    def test_a_level_over_the_top_of_the_scale_does_not_draw_outside_it(self):
        bridge = Bridge()
        self.assertEqual(Bridge._share(6.0, -60.0, 0.0), 1.0)
        self.assertEqual(Bridge._share(-120.0, -60.0, 0.0), 0.0)
        bridge.feed([3.0, 3.0], [1.0, 1.0], [6.0, 6.0], [2.0, 2.0], -40.0,
                    0.0)
        self.drawn(bridge)

    def test_left_alone_the_needles_come_to_rest(self):
        clock = [1000.0]
        with mock.patch("audio_filters.scopes.time.monotonic",
                        lambda: clock[0]):
            bridge = Bridge()
            bridge.feed([-6.0, -6.0], [-12.0, -12.0], [-6.0, -6.0],
                        [-12.0, -12.0], -6.0, -14.0)
            self.assertFalse(bridge.at_rest())
            frames = 0
            while bridge.settle():
                clock[0] += 1 / 30
                frames += 1
                self.assertLess(frames, 600, "the needles never came down")
        self.assertTrue(bridge.at_rest())
        # A needle falls; it does not drop. More than a second, less than
        # ten.
        self.assertGreater(frames, 30)

    def test_and_at_rest_they_ask_for_nothing_to_be_painted(self):
        """The page calls this for as long as it is on screen."""
        bridge = Bridge()
        self.assertTrue(bridge.at_rest())
        with mock.patch.object(bridge, "update") as update:
            self.assertFalse(bridge.settle())
        update.assert_not_called()

    def test_a_clock_that_goes_backwards_does_not_send_the_needles_up(self):
        """Not something a monotonic clock does, and not something to
        find out from a meter reading six million decibels."""
        clock = [1000.0]
        with mock.patch("audio_filters.scopes.time.monotonic",
                        lambda: clock[0]):
            bridge = Bridge()
            bridge.feed([-6.0, -6.0], [-12.0, -12.0], [-6.0, -6.0],
                        [-12.0, -12.0], -6.0, -14.0)
            clock[0] -= 500.0
            bridge.settle()
        self.assertLessEqual(bridge._out[0].level, -12.0)

    def test_a_peak_is_held_long_enough_to_be_read(self):
        clock = [1000.0]
        with mock.patch("audio_filters.scopes.time.monotonic",
                        lambda: clock[0]):
            bridge = Bridge()
            bridge.feed([-3.0, -3.0], [-12.0, -12.0], [-3.0, -3.0],
                        [-12.0, -12.0], 0.0, -14.0)
            clock[0] += 0.5
            bridge.settle()
            self.assertEqual(bridge._out[0].held, -3.0)
            clock[0] += 2.0
            bridge.settle()
            self.assertLess(bridge._out[0].held, -3.0)

    def test_the_figures_draw_with_and_without_a_passage(self):
        figures = Figures()
        figures.words = {"before": "Before", "after": "After",
                         "loudness": "Loudness", "peak": "True peak",
                         "floor": "Noise floor"}
        figures.show_as([(-25.5, -16.0), (-8.3, -1.0), (-41.5, -58.6)],
                        target=-16.0, ceiling=-1.0)
        self.drawn(figures)
        figures.show_as([(None, None)] * 3)
        self.drawn(figures)

    def test_a_loudness_on_target_is_good_and_one_off_it_is_not(self):
        figures = Figures()
        figures.show_as([(-25.5, -16.2), (-8.3, -1.0), (-41.5, -58.6)],
                        target=-16.0, ceiling=-1.0)
        self.assertEqual(figures._verdict(0, -16.2), "ok")
        self.assertEqual(figures._verdict(0, -19.0), "warn")

    def test_a_peak_over_the_ceiling_is_said_to_be(self):
        figures = Figures()
        figures.show_as([(None, None)] * 3, target=-16.0, ceiling=-1.0)
        self.assertEqual(figures._verdict(1, -1.0), "ok")
        self.assertEqual(figures._verdict(1, 0.4), "crit")

    def test_with_no_target_set_nothing_is_judged(self):
        figures = Figures()
        figures.show_as([(-25.5, -16.2), (-8.3, -1.0), (-41.5, -58.6)])
        self.assertEqual(figures._verdict(0, -30.0), "text")

    def test_the_wave_draws_and_marks_where_the_player_is(self):
        wave = Wave()
        low = [-abs(math.sin(index / 9)) for index in range(1200)]
        high = [abs(math.sin(index / 9)) for index in range(1200)]
        wave.rest((low, high), ([v / 2 for v in low], [v / 2 for v in high]))
        wave.head(0.4)
        self.drawn(wave)
        wave.head(None)
        self.drawn(wave)

    def test_a_click_on_the_wave_says_how_far_along(self):
        wave = Wave()
        wave.resize(416, 58)
        wave.rest(([-0.5] * 400, [0.5] * 400), ([-0.5] * 400, [0.5] * 400))
        sought = self.heard(wave.sought)
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton,
                         pos=QPoint(208, 20))
        self.assertAlmostEqual(sought[0], 0.5, delta=0.01)

    def test_a_click_past_either_end_is_that_end(self):
        wave = Wave()
        wave.resize(416, 58)
        wave.rest(([-0.5] * 400, [0.5] * 400), ([-0.5] * 400, [0.5] * 400))
        sought = self.heard(wave.sought)
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton, pos=QPoint(1, 20))
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton,
                         pos=QPoint(415, 20))
        self.assertEqual(sought, [0.0, 1.0])

    def test_with_nothing_rendered_a_click_asks_for_nothing(self):
        wave = Wave()
        wave.resize(416, 58)
        sought = self.heard(wave.sought)
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton,
                         pos=QPoint(208, 20))
        self.assertEqual(sought, [])

    def test_the_curve_is_the_compressors_own_arithmetic(self):
        """Below the threshold what goes in comes out; above it, each
        *ratio* decibels in are one out."""
        curve = Curve()
        curve.show_as(-18.0, 3.0, 0.0, True)
        self.assertAlmostEqual(curve.out(-30.0), -30.0)
        self.assertAlmostEqual(curve.out(-18.0), -18.0)
        self.assertAlmostEqual(curve.out(-6.0), -14.0)
        self.assertAlmostEqual(curve.out(0.0), -12.0)

    def test_make_up_gain_lifts_the_whole_line(self):
        curve = Curve()
        curve.show_as(-18.0, 3.0, 4.0, True)
        self.assertAlmostEqual(curve.out(-30.0), -26.0)
        self.assertAlmostEqual(curve.out(-6.0), -10.0)

    def test_the_curve_draws_lit_unlit_and_with_a_dot_riding_it(self):
        curve = Curve()
        for lit in (True, False):
            curve.show_as(-24.0, 4.0, 3.0, lit)
            for level in (None, -40.0, -6.0, 3.0, -200.0):
                curve.dot(level)
                self.drawn(curve)

    def test_every_instrument_draws_in_both_themes(self):
        themes = theme.discover(paths.THEMES)
        before = theme.in_force()
        self.addCleanup(theme.use, before)
        seen = []
        for name in ("light", "dark"):
            theme.use(themes[name])
            scope = Spectrum()
            scope.rest(self.CENTRES, self.levels(-60), self.levels(-40))
            seen.append(self.drawn(scope).pixelColor(4, 4).name())
        # Asked at the moment of painting: the same widget class in
        # another theme is another colour.
        self.assertNotEqual(seen[0], seen[1])


if __name__ == "__main__":
    unittest.main()
