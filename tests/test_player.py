"""The player in the drawer: the queue, the arithmetic and the controls.

Playing a sound needs a sound card, which a test machine may not have, so
what is tested here is everything up to the audio: that an episode's clips
become one bar, that seeking lands in the right clip, that one clip ending
starts the next, and that a file that will not play is reported rather than
swallowed. One test does decode a real file, because the bar is drawn from
the lengths in the show file and nothing else would notice when they drift
from what is on disk.
"""
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer, QUrl           # noqa: E402
from PySide6.QtMultimedia import QMediaPlayer                 # noqa: E402
from PySide6.QtWidgets import QApplication                    # noqa: E402

from podlibre import i18n                                     # noqa: E402
from podlibre.ui.player import (COVER, LEAST_COVER, Player,   # noqa: E402
                                locate, spoken)

RATE = 8000


def a_wav(path: str, seconds: float) -> str:
    """A real, readable file of *seconds*. Silence: nothing listens to it."""
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(struct.pack(f"<{int(RATE * seconds)}h",
                                       *([0] * int(RATE * seconds))))
    return path


class PlayerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.folder = tempfile.mkdtemp(prefix="podlibre-player-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.player = Player()
        self.addCleanup(self.player.deleteLater)
        # Let go of the file before the folder is removed. `deleteLater`
        # only schedules the deletion, so the decoder was still holding a
        # path that had gone and said so, over every other test's output.
        self.addCleanup(self.player.player.setSource, QUrl())
        self.made = 0

    def clip(self, seconds: float = 1.0) -> str:
        """A real file. Real, because a player handed a path that is not
        there fills the test output with the decoder complaining, and a
        noisy suite is one nobody reads."""
        self.made += 1
        return a_wav(os.path.join(self.folder, f"take{self.made}.wav"),
                     seconds)


class TestSayingTheTime(unittest.TestCase):
    def test_under_a_minute(self):
        self.assertEqual(spoken(7_000), "0:07")

    def test_minutes_and_seconds(self):
        self.assertEqual(spoken(4 * 60_000 + 31_000), "4:31")

    def test_an_hour_brings_a_third_number(self):
        self.assertEqual(spoken(3 * 3_600_000 + 4 * 60_000 + 5_000), "3:04:05")

    def test_before_the_beginning_is_the_beginning(self):
        """Skipping back thirty seconds from ten in is not -0:20."""
        self.assertEqual(spoken(-5_000), "0:00")


class TestFindingAPointInTheEpisode(unittest.TestCase):
    LENGTHS = [10_000, 5_000, 20_000]

    def test_the_first_clip(self):
        self.assertEqual(locate(self.LENGTHS, 3_000), (0, 3_000))

    def test_the_boundary_belongs_to_the_clip_after_it(self):
        self.assertEqual(locate(self.LENGTHS, 10_000), (1, 0))

    def test_the_last_clip(self):
        self.assertEqual(locate(self.LENGTHS, 20_000), (2, 5_000))

    def test_past_the_end_is_the_end(self):
        """A slider dragged to the far right asks to be at the end. Rounding
        the other way there leaves it playing for ever."""
        self.assertEqual(locate(self.LENGTHS, 999_000), (2, 20_000))

    def test_with_nothing_to_play(self):
        self.assertEqual(locate([], 4_000), (0, 0))


class TestWhatItIsGiven(PlayerTestCase):
    def test_with_nothing_open_the_controls_are_off(self):
        self.assertFalse(self.player.play_button.isEnabled())
        self.assertEqual(self.player.title.text(), i18n.t("player.nothing"))

    def test_an_episode_turns_them_on(self):
        self.player.set_episode("Le son du silence",
                                [(self.clip(), 10_000)])
        self.assertTrue(self.player.play_button.isEnabled())
        self.assertTrue(self.player.scrub.isEnabled())
        self.assertEqual(self.player.title.text(), "Le son du silence")

    def test_the_bar_is_the_whole_episode_not_one_clip(self):
        self.player.set_episode("Two", [(self.clip(), 10_000),
                                        (self.clip(), 5_000)])
        self.assertEqual(self.player.length(), 15_000)
        self.assertEqual(self.player.scrub.maximum(), 15_000)
        self.assertEqual(self.player.total.text(), "0:15")

    def test_every_control_says_what_it_is_from_the_start(self):
        """Before any change of language, not only after one."""
        for name in ("play_button", "back_button", "on_button", "speed",
                     "volume", "scrub"):
            self.assertTrue(getattr(self.player, name).toolTip(), name)

    def test_the_whole_title_is_in_the_tooltip(self):
        """The label is allowed to cut it short rather than widen the
        window, so the whole of it has to be somewhere."""
        long = "An episode with a name far longer than the drawer is wide"
        self.player.set_episode(long, [(self.clip(), 1_000)])
        self.assertEqual(self.player.title.toolTip(), long)

    def test_the_same_episode_again_goes_on_playing(self):
        """The window hands the episode over at every redraw -- a field
        saved, a step opened -- and each one took the audio back to 0:00."""
        clips = [(self.clip(), 10_000), (self.clip(), 5_000)]
        self.player.set_episode("Two", clips)
        self.player.seek(12_000)
        with mock.patch.object(self.player.player, "stop") as stopped:
            self.player.set_episode("Two, renamed", clips)
        self.assertFalse(stopped.called)
        self.assertEqual(self.player.before(), 10_000)
        self.assertEqual(self.player.title.text(), "Two, renamed")

    def test_and_other_clips_start_from_the_top(self):
        self.player.set_episode("Two", [(self.clip(), 10_000),
                                        (self.clip(), 5_000)])
        self.player.seek(12_000)
        self.player.set_episode("Two", [(self.clip(), 10_000)])
        self.assertEqual(self.player.before(), 0)

    def test_closing_the_episode_empties_it(self):
        self.player.set_episode("Gone", [(self.clip(), 10_000)])
        self.player.clear()
        self.assertEqual(self.player.length(), 0)
        self.assertFalse(self.player.play_button.isEnabled())
        self.assertEqual(self.player.title.text(), i18n.t("player.nothing"))


class TestTheArtwork(PlayerTestCase):
    """A square as tall as the drawer, with the name and the controls as
    one block beside it.

    At 56 pixels it was a bullet point beside the name, with the title at
    the top of three hundred pixels of drawer and the controls at the foot
    of it -- a layout nothing in which was asked to fill the room.
    """

    def setUp(self):
        super().setUp()
        # Shown, because a hidden widget keeps the size it is given and is
        # told about it only when it appears.
        self.player.show()
        self.addCleanup(self.player.hide)

    def a_picture(self, side: int = COVER):
        from PySide6.QtGui import QColor, QPixmap

        block = QPixmap(side, side)
        block.fill(QColor("#76236a"))
        return block

    def test_the_cover_is_as_tall_as_the_player(self):
        for height, side in ((300, COVER), (120, 100)):
            self.player.resize(900, height)
            self.app.processEvents()
            self.assertEqual(self.player.cover.side, side, f"at {height}")

    def test_and_never_smaller_than_it_is_worth_drawing(self):
        self.player.resize(900, 40)
        self.app.processEvents()
        self.assertEqual(self.player.cover.side, LEAST_COVER)

    def test_the_picture_is_scaled_to_whatever_that_is(self):
        """Down from the one handed over, which comes at the biggest size
        the player will ever draw it."""
        self.player.resize(900, 300)
        self.player.set_episode("Pilot", [(self.clip(), 1_000)],
                                self.a_picture())
        self.player.resize(900, 140)
        self.app.processEvents()
        drawn = self.player.cover.pixmap()
        self.assertEqual(drawn.width(), self.player.cover.side)

    def test_but_the_square_gives_up_its_width_before_the_window_does(self):
        """A label with a picture in it reports that picture as the
        smallest it can be, so a cover this size became a width the window
        could not be dragged below."""
        self.player.resize(900, 300)
        self.player.set_episode("Pilot", [(self.clip(), 1_000)],
                                self.a_picture())
        self.app.processEvents()
        self.assertEqual(self.player.cover.minimumSizeHint().width(), 0)
        self.assertEqual(self.player.cover.sizeHint().width(), COVER)


class TestMovingAbout(PlayerTestCase):
    def setUp(self):
        super().setUp()
        # The lengths the show file holds, which is what the bar is drawn
        # from; the files themselves are a second each and are only there so
        # that loading one is not an error.
        self.player.set_episode("Three", [(self.clip(), 10_000),
                                          (self.clip(), 5_000),
                                          (self.clip(), 20_000)])

    def test_seeking_into_a_later_clip_loads_that_clip(self):
        self.player.seek(17_000)
        self.assertEqual(self.player._at, 2)
        self.assertEqual(self.player.before(), 15_000)

    def test_skipping_back_at_the_start_stays_at_the_start(self):
        self.player.seek(0)
        self.player.skip(-30_000)
        self.assertEqual(self.player._at, 0)
        self.assertEqual(self.player.elapsed.text(), "0:00")

    def test_skipping_on_past_the_end_stops_at_the_end(self):
        self.player.seek(30_000)
        self.player.skip(30_000)
        self.assertEqual(self.player._at, 2)
        self.assertEqual(self.player.elapsed.text(), spoken(35_000))

    def test_one_clip_ending_starts_the_next(self):
        self.player._status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(self.player._at, 1)

    def test_and_the_last_one_ending_stops(self):
        self.player.seek(35_000)
        self.player._status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(self.player._at, 2)
        self.assertEqual(self.player.elapsed.text(), spoken(35_000))

    def test_a_speed_reaches_the_player(self):
        self.player.set_speed(1.5)
        self.assertAlmostEqual(self.player.player.playbackRate(), 1.5)
        self.assertEqual(self.player.speed.currentData(), 1.5)

    def test_the_volume_is_not_linear(self):
        """Half way up a linear slider is nearly as loud as the top, which
        is why the desktop's own conversion is used."""
        self.player.volume.setValue(100)
        loud = self.player.output.volume()
        self.player.volume.setValue(50)
        half = self.player.output.volume()
        self.assertLess(half, loud / 2)
        self.assertGreater(half, 0.0)


class TestSayingWhereItIs(PlayerTestCase):
    """What a page reads to draw something about the sound: a cursor on a
    wave, the needle of a meter."""

    def test_with_nothing_loaded_there_is_no_position(self):
        """None, not zero: zero is a place in an episode."""
        self.assertIsNone(self.player.where())

    def test_it_names_the_files_in_the_order_they_play(self):
        one, two = self.clip(), self.clip()
        self.player.set_episode("Two", [(one, 10_000), (two, 5_000)])
        files, position, playing = self.player.where()
        self.assertEqual(files, (one, two))
        self.assertEqual(position, 0)
        self.assertFalse(playing)

    def test_the_position_is_across_all_of_them(self):
        self.player.set_episode("Two", [(self.clip(), 10_000),
                                        (self.clip(), 5_000)])
        self.player.seek(12_000)
        self.assertEqual(self.player.where()[1], self.player.position())
        self.assertGreaterEqual(self.player.where()[1], 10_000)

    def test_moving_is_what_the_player_itself_says(self):
        self.player.set_episode("One", [(self.clip(), 1_000)])
        with mock.patch.object(
                self.player.player, "playbackState",
                return_value=QMediaPlayer.PlaybackState.PlayingState):
            self.assertTrue(self.player.where()[2])

    def test_a_place_asked_for_while_a_file_opens_is_kept_until_it_has(self):
        """A file still being opened cannot be sought, and the player does
        not remember being asked: the clip started from its beginning."""
        self.player.set_episode("One", [(self.clip(), 30_000)])
        with mock.patch.object(
                self.player.player, "mediaStatus",
                return_value=QMediaPlayer.MediaStatus.LoadingMedia), \
                mock.patch.object(self.player.player,
                                  "setPosition") as moved:
            self.player.seek(12_000)
            moved.assert_not_called()
            # Said to be there already, so a cursor drawn from it does not
            # jump to the start and back.
            self.assertEqual(self.player.where()[1], 12_000)
            self.player._status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
            moved.assert_called_once_with(12_000)

    def test_and_is_gone_to_once_and_not_again(self):
        self.player.set_episode("One", [(self.clip(), 30_000)])
        with mock.patch.object(
                self.player.player, "mediaStatus",
                return_value=QMediaPlayer.MediaStatus.LoadingMedia):
            self.player.seek(12_000)
        with mock.patch.object(self.player.player, "setPosition") as moved:
            self.player._status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
            self.player._status_changed(QMediaPlayer.MediaStatus.BufferedMedia)
        moved.assert_called_once_with(12_000)

    def test_in_a_file_that_is_open_it_is_gone_to_at_once(self):
        self.player.set_episode("One", [(self.clip(), 30_000)])
        with mock.patch.object(
                self.player.player, "mediaStatus",
                return_value=QMediaPlayer.MediaStatus.LoadedMedia), \
                mock.patch.object(self.player.player,
                                  "setPosition") as moved:
            self.player.seek(12_000)
        moved.assert_called_once_with(12_000)

    def test_another_episode_forgets_a_place_asked_for_in_the_last(self):
        self.player.set_episode("One", [(self.clip(), 30_000)])
        with mock.patch.object(
                self.player.player, "mediaStatus",
                return_value=QMediaPlayer.MediaStatus.LoadingMedia):
            self.player.seek(12_000)
        self.player.set_episode("Two", [(self.clip(), 30_000)])
        with mock.patch.object(self.player.player, "setPosition") as moved:
            self.player._status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        moved.assert_not_called()

    def test_pausing_stops_what_is_playing(self):
        self.player.set_episode("One", [(self.clip(), 1_000)])
        with mock.patch.object(
                self.player.player, "playbackState",
                return_value=QMediaPlayer.PlaybackState.PlayingState), \
                mock.patch.object(self.player.player, "pause") as pause:
            self.player.pause()
        pause.assert_called_once_with()

    def test_and_does_not_start_what_is_not(self):
        """Why it is not `toggle`: a page finished with the player must
        not set it going."""
        self.player.set_episode("One", [(self.clip(), 1_000)])
        with mock.patch.object(self.player.player, "play") as play, \
                mock.patch.object(self.player.player, "pause") as pause:
            self.player.pause()
        play.assert_not_called()
        pause.assert_not_called()


class TestWhenItWillNotPlay(PlayerTestCase):
    def test_the_reason_is_said_rather_than_swallowed(self):
        said = []
        self.player.said.connect(said.append)
        self.player._went_wrong(QMediaPlayer.Error.ResourceError, "no such file")
        self.assertEqual(len(said), 1)
        self.assertIn("no such file", said[0])

    def test_and_a_silent_failure_still_says_something(self):
        said = []
        self.player.said.connect(said.append)
        self.player._went_wrong(QMediaPlayer.Error.ResourceError, "")
        self.assertEqual(said, [i18n.t("player.failed_quietly")])


class TestAgainstARealFile(PlayerTestCase):
    """The one test that decodes something. The bar is drawn from the
    lengths the show file holds, and nothing else would notice them drifting
    from what is on disk."""

    def test_the_decoder_corrects_a_length_the_show_file_got_wrong(self):
        path = self.clip(2.0)
        self.player.set_episode("Real", [(path, 9_000)])   # the wrong length
        self.assertEqual(self.player.length(), 9_000)

        loop = QEventLoop()
        QTimer.singleShot(5_000, loop.quit)
        self.player.player.durationChanged.connect(
            lambda ms: loop.quit() if ms > 0 else None)
        loop.exec()

        self.assertAlmostEqual(self.player.length(), 2_000, delta=200)
        self.assertEqual(self.player.total.text(), "0:02")


if __name__ == "__main__":
    unittest.main()
