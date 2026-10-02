"""Tests for :mod:`podlibre.i18n` and the shipped catalogues.

The parity test is the one that earns its place. Six languages drift: somebody
adds a string in English and the other five quietly show a key, which nobody
notices until a user does.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from podlibre import i18n                                 # noqa: E402

LOCALES = os.path.join(ROOT, "locales")
#: The languages promised for the first release.
PROMISED = ("en", "fr", "de", "nl", "it", "es")
#: Written for the first release. The rest are waiting for translators, and an
#: untranslated entry falls back to English rather than showing its key.
TRANSLATED = ("en", "fr", "de")


def keys(code: str) -> set[str]:
    with open(os.path.join(LOCALES, f"{code}.po"), encoding="utf-8") as handle:
        text = handle.read()
    return {line.split('"', 2)[1] for line in text.splitlines()
            if line.startswith("msgid ") and line != 'msgid ""'}


class TestTheShippedCatalogues(unittest.TestCase):
    def test_all_six_languages_are_there(self):
        for code in PROMISED:
            self.assertTrue(
                os.path.isfile(os.path.join(LOCALES, f"{code}.po")), code)
            self.assertIn(code, i18n.LANGUAGES)

    def test_every_catalogue_offers_the_same_keys(self):
        """Six languages drift. This is what stops them."""
        english = keys("en")
        for code in PROMISED:
            self.assertEqual(keys(code), english,
                             f"{code}.po does not match en.po")

    def test_the_written_ones_are_actually_written(self):
        for code in TRANSLATED:
            catalogue = i18n.load(LOCALES, code)
            self.assertEqual(len(catalogue.strings), len(keys("en")), code)

    def test_an_untranslated_language_falls_back_to_english(self):
        dutch = i18n.load(LOCALES, "nl")
        self.assertEqual(dutch.get("shows.title"), "Shows")

    def test_the_translations_are_not_the_english(self):
        english, french = i18n.load(LOCALES, "en"), i18n.load(LOCALES, "fr")
        for key in ("shows.title", "tasks.stop", "workflow.done",
                    "activity.transcribe.title"):
            self.assertNotEqual(french.get(key), english.get(key), key)

    def test_every_shipped_activity_has_a_name(self):
        from podlibre import workflow as W
        english = i18n.load(LOCALES, "en")
        for activity in W.BUILTIN_ACTIVITIES:
            self.assertNotEqual(english.get(activity.title_key),
                                activity.title_key,
                                f"{activity.id} has no title")

    def test_every_phase_has_a_name(self):
        from podlibre import workflow as W
        english = i18n.load(LOCALES, "en")
        for phase in W.PHASES + (W.OTHER_PHASE,):
            key = W.phase_title_key(phase)
            self.assertNotEqual(english.get(key), key, phase)

    def test_a_substitution_survives_translation(self):
        for code in TRANSLATED:
            catalogue = i18n.load(LOCALES, code)
            rendered = catalogue.get("workflow.steps_done", done=4, total=13)
            self.assertIn("4", rendered, code)
            self.assertIn("13", rendered, code)


class TestTheModuleLevelCatalogue(unittest.TestCase):
    def tearDown(self):
        i18n.set_language(LOCALES, "en")

    def test_setting_a_language_changes_what_t_returns(self):
        i18n.set_language(LOCALES, "en")
        self.assertEqual(i18n.t("tasks.stop"), "Stop")
        i18n.set_language(LOCALES, "fr")
        self.assertEqual(i18n.t("tasks.stop"), "Arrêter")

    def test_an_unknown_key_shows_as_itself(self):
        i18n.set_language(LOCALES, "en")
        self.assertEqual(i18n.t("no.such.string"), "no.such.string")


if __name__ == "__main__":
    unittest.main()
