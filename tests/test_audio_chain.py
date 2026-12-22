"""What the audio filters are, in what order, and the presets built on them.

One table says which filters exist, what each can be set to and what it is
set to before anybody touches it. The page draws its dials from that table,
the step runs from it and the preview runs from it, so what is tested here
is that the table holds together: that anything read from a show file comes
out as something every filter can be run from, that the order is the order
the sound should take, and that a preset is a whole configuration and lands
where its name says.
"""
import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))

from audio_filters import chain, presets                      # noqa: E402

HAVE_AUDIO = all(importlib.util.find_spec(name) is not None
                 for name in ("numpy", "pedalboard"))
RATE = 48000


class TestTheFiltersThereAre(unittest.TestCase):
    def test_they_run_in_the_order_the_sound_should_take(self):
        """Noise out first, so the compressor does not bring it up; level
        last, so nothing after it moves what it set."""
        self.assertEqual([one.id for one in chain.FILTERS],
                         ["reduce_noise", "compress", "normalise_peak",
                          "normalise_loudness"])

    def test_noise_reduction_is_off_until_somebody_asks_for_it(self):
        """It is the one filter that can make a good recording worse."""
        on = {one.id: one.on for one in chain.FILTERS}
        self.assertEqual(on, {"reduce_noise": False, "compress": True,
                              "normalise_peak": True,
                              "normalise_loudness": True})

    def test_every_default_is_inside_its_own_range(self):
        for one in chain.FILTERS:
            for knob in one.knobs:
                self.assertLessEqual(knob.low, knob.default,
                                     (one.id, knob.key))
                self.assertLessEqual(knob.default, knob.high,
                                     (one.id, knob.key))

    def test_a_dial_drawn_on_a_logarithm_never_reaches_zero(self):
        for one in chain.FILTERS:
            for knob in one.knobs:
                if knob.log:
                    self.assertGreater(knob.low, 0, (one.id, knob.key))

    def test_the_defaults_are_what_a_spoken_podcast_is_given(self):
        values = chain.defaults()
        self.assertEqual(values["normalise_loudness"]["target_lufs"], -16.0)
        self.assertEqual(values["normalise_loudness"]["ceiling_dbfs"], -1.0)
        self.assertEqual(values["compress"]["ratio"], 3.0)
        self.assertEqual(values["reduce_noise"]["highpass_hz"], 80.0)

    @unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
    def test_every_filter_names_a_function_that_takes_its_dials(self):
        """The table and the functions are in two files, and nothing else
        would notice one renamed without the other."""
        import inspect

        from audio_filters import filters

        for one in chain.FILTERS:
            accepted = inspect.signature(getattr(filters, one.runs)).parameters
            for knob in one.knobs:
                self.assertIn(knob.key, accepted, one.id)
            self.assertEqual("rate" in accepted, one.wants_rate, one.id)


class TestReadingWhatWasKept(unittest.TestCase):
    def test_nothing_kept_is_the_defaults(self):
        self.assertEqual(chain.clamped(None), chain.defaults())
        self.assertEqual(chain.clamped({}), chain.defaults())

    def test_what_is_missing_is_filled_in(self):
        """A show file written before the compressor had an attack dial."""
        kept = {"compress": {"on": True, "threshold_db": -30.0, "ratio": 2.0}}
        values = chain.clamped(kept)
        self.assertEqual(values["compress"]["threshold_db"], -30.0)
        self.assertEqual(values["compress"]["attack_ms"],
                         chain.BY_ID["compress"].knobs[2].default)
        self.assertIn("normalise_loudness", values)

    def test_from_the_fallback_before_the_filters_own(self):
        fallback = {"compress": {"ratio": 6.0},
                    "reduce_noise": {"on": True}}
        values = chain.clamped({"compress": {"threshold_db": -30.0}},
                               fallback)
        self.assertEqual(values["compress"]["ratio"], 6.0)
        self.assertEqual(values["compress"]["threshold_db"], -30.0)
        self.assertTrue(values["reduce_noise"]["on"])

    def test_a_number_out_of_range_is_brought_into_it(self):
        values = chain.clamped({"compress": {"ratio": 400.0,
                                             "threshold_db": -500.0}})
        self.assertEqual(values["compress"]["ratio"], 20.0)
        self.assertEqual(values["compress"]["threshold_db"], -60.0)

    def test_something_that_is_not_a_number_reads_as_missing(self):
        """A settings file somebody edited is not a reason for the page not
        to open."""
        values = chain.clamped({"compress": {"ratio": "lots",
                                             "threshold_db": None,
                                             "attack_ms": True},
                                "normalise_peak": "yes"})
        self.assertEqual(values, chain.defaults())

    def test_a_whole_number_and_the_same_fraction_are_one_setting(self):
        self.assertEqual(chain.clamped({"compress": {"ratio": 3}}),
                         chain.clamped({"compress": {"ratio": 3.0}}))


class TestWhatIsOn(unittest.TestCase):
    def only(self, *ids):
        values = chain.defaults()
        for one in chain.FILTERS:
            values[one.id]["on"] = one.id in ids
        return values

    def test_the_ones_that_are_on_come_back_in_running_order(self):
        values = self.only("normalise_loudness", "reduce_noise")
        self.assertEqual([one.id for one, _numbers in chain.chosen(values)],
                         ["reduce_noise", "normalise_loudness"])

    def test_each_with_its_own_numbers_and_nothing_else(self):
        (one, numbers), = chain.chosen(self.only("normalise_peak"))
        self.assertEqual(numbers, {"ceiling_dbfs": -1.0})

    def test_one_filter_names_the_file_for_what_it_did(self):
        self.assertEqual(chain.suffix(self.only("compress")), "compressed")
        self.assertEqual(chain.suffix(self.only("reduce_noise")), "denoised")

    def test_several_name_it_for_all_of_them(self):
        self.assertEqual(chain.suffix(self.only("compress",
                                                "normalise_peak")),
                         "filtered")


@unittest.skipUnless(HAVE_AUDIO, "numpy or pedalboard is not installed")
class TestRunningTheChain(unittest.TestCase):
    def setUp(self):
        import numpy as np

        t = np.arange(3 * RATE) / RATE
        self.audio = np.tile((0.05 * np.sin(2 * np.pi * 300 * t))
                             .astype(np.float32), (2, 1))

    def test_with_nothing_on_the_sound_comes_back_untouched(self):
        import numpy as np

        values = chain.defaults()
        for one in chain.FILTERS:
            values[one.id]["on"] = False
        after = chain.process(self.audio, RATE, values)
        self.assertTrue(np.array_equal(after, self.audio))

    def test_the_numbers_reach_the_filters(self):
        from audio_filters import loudness

        values = chain.defaults()
        values["normalise_loudness"]["target_lufs"] = -23.0
        after = chain.process(self.audio, RATE, values)
        self.assertAlmostEqual(loudness.integrated(after, RATE), -23.0,
                               delta=0.5)

    def test_the_tap_hears_each_filter_that_ran_and_no_other(self):
        values = chain.defaults()               # noise reduction is off
        heard = []
        chain.process(self.audio, RATE, values,
                      tap=lambda which, was, now: heard.append(which))
        self.assertEqual(heard, ["compress", "normalise_peak",
                                 "normalise_loudness"])

    def test_and_is_given_the_sound_on_either_side_of_it(self):
        import numpy as np

        values = chain.defaults()
        sides = {}
        after = chain.process(
            self.audio, RATE, values,
            tap=lambda which, was, now: sides.__setitem__(which, (was, now)))
        self.assertTrue(np.array_equal(sides["compress"][0], self.audio))
        self.assertIs(sides["normalise_peak"][0], sides["compress"][1])
        self.assertIs(sides["normalise_loudness"][1], after)


class TestThePresets(unittest.TestCase):
    def test_the_everyday_one_is_the_filters_as_they_come(self):
        self.assertEqual(presets.values(presets.STANDARD), chain.defaults())
        self.assertEqual(next(iter(presets.PRESETS)), presets.STANDARD)

    def test_every_preset_is_a_whole_configuration(self):
        """Written as differences, handed out whole: choosing one must set
        every dial, including the ones it does not mention."""
        for preset_id in presets.PRESETS:
            values = presets.values(preset_id)
            for one in chain.FILTERS:
                self.assertEqual(set(values[one.id]),
                                 {"on"} | {knob.key for knob in one.knobs},
                                 preset_id)

    def test_a_preset_only_names_dials_that_exist(self):
        for preset_id, differences in presets.PRESETS.items():
            for filter_id, numbers in differences.items():
                known = {"on"} | {knob.key
                                  for knob in chain.BY_ID[filter_id].knobs}
                self.assertLessEqual(set(numbers), known, preset_id)

    def test_and_nothing_it_asks_for_is_out_of_range(self):
        """Clamping would hide it: the preset would say -70 and do -60."""
        for preset_id, differences in presets.PRESETS.items():
            values = presets.values(preset_id)
            for filter_id, numbers in differences.items():
                for key, asked in numbers.items():
                    self.assertEqual(values[filter_id][key], asked,
                                     (preset_id, filter_id, key))

    def test_no_two_presets_are_the_same_thing(self):
        seen = [presets.values(preset_id) for preset_id in presets.PRESETS]
        for index, one in enumerate(seen):
            self.assertNotIn(one, seen[:index])

    def test_each_one_is_recognised_as_itself(self):
        for preset_id in presets.PRESETS:
            self.assertEqual(presets.matching(presets.values(preset_id)),
                             preset_id)

    def test_whole_numbers_from_a_show_file_still_match(self):
        kept = presets.values("mono")
        kept["normalise_loudness"]["target_lufs"] = -19
        self.assertEqual(presets.matching(kept), "mono")

    def test_a_preset_nudged_is_nobodys_but_the_users(self):
        kept = presets.values("voice")
        kept["compress"]["ratio"] = 3.5
        self.assertIsNone(presets.matching(kept))

    def test_they_aim_where_their_names_say(self):
        """-16 LUFS for stereo speech, -19 for the same loudness in mono,
        -23 for broadcast: the numbers a host or a broadcaster asks for."""
        target = {preset_id:
                  presets.values(preset_id)["normalise_loudness"]["target_lufs"]
                  for preset_id in presets.PRESETS}
        self.assertEqual(target["voice"], -16.0)
        self.assertEqual(target["mono"], -19.0)
        self.assertEqual(target["broadcast"], -23.0)
        self.assertEqual(target["loud"], -14.0)

    def test_only_the_noisy_room_reduces_noise(self):
        on = [preset_id for preset_id in presets.PRESETS
              if presets.values(preset_id)["reduce_noise"]["on"]]
        self.assertEqual(on, ["noisy_room"])

    def test_every_preset_keeps_a_ceiling_under_full_scale(self):
        """A lossy encoder overshoots what it is given."""
        for preset_id in presets.PRESETS:
            values = presets.values(preset_id)
            self.assertLessEqual(
                values["normalise_loudness"]["ceiling_dbfs"], -1.0, preset_id)

    def test_every_preset_and_every_dial_has_its_words_in_every_language(self):
        import glob

        wanted = ["preset.label", "preset.custom", "preset.mine",
                  "preset.save", "preset.save.hint", "preset.saved"]
        for preset_id in presets.PRESETS:
            wanted += [f"preset.{preset_id}.title", f"preset.{preset_id}.hint"]
        for one in chain.FILTERS:
            wanted += [f"filter.{one.id}.title", f"filter.{one.id}.short",
                       f"filter.{one.id}.hint"]
            wanted += [f"knob.{knob.key}" for knob in one.knobs]
        catalogues = glob.glob(os.path.join(ROOT, "plugins", "audio_filters",
                                            "locales", "*.po"))
        self.assertEqual(len(catalogues), 6)
        for path in catalogues:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for key in wanted:
                self.assertIn(f'msgid "{key}"', text,
                              os.path.basename(path))


if __name__ == "__main__":
    unittest.main()
