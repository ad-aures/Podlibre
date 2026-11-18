"""Tests for :mod:`podlibre.i18n` and the shipped catalogues.

The parity test is the one that earns its place. Six languages drift: somebody
adds a string in English and the other five quietly show a key, which nobody
notices until a user does.
"""
import os
import re
import tempfile
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from podlibre import i18n                                 # noqa: E402

LOCALES = os.path.join(ROOT, "locales")
#: The languages promised for the first release.
PROMISED = ("en", "fr", "de", "nl", "it", "es")
#: All six are written. An entry that is somehow missing still falls back to
#: English rather than showing its key, which is what keeps a half-finished
#: translation usable while it is being worked on.
TRANSLATED = PROMISED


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

    def test_a_missing_entry_falls_back_to_english(self):
        """Every shipped language is translated now, so this is tested with a
        catalogue that genuinely lacks a key rather than with a language that
        happens to be unfinished today."""
        with tempfile.TemporaryDirectory() as tmp:
            for code, body in (
                    ("en", 'msgid "only.in.english"\nmsgstr "Fallback"\n'),
                    ("xx", 'msgid "something.else"\nmsgstr "Iets"\n')):
                with open(os.path.join(tmp, f"{code}.po"), "w",
                          encoding="utf-8") as handle:
                    handle.write(body)
            self.assertEqual(
                i18n.load(tmp, "xx").get("only.in.english"), "Fallback")

    def test_a_key_in_no_catalogue_at_all_comes_back_as_itself(self):
        """Better a visible key than an empty label nobody can trace."""
        self.assertEqual(i18n.load(LOCALES, "fr").get("no.such.key"),
                         "no.such.key")

    def test_the_translations_are_not_the_english(self):
        """A catalogue filled with the English strings would pass every count
        and every key check, and be no translation at all."""
        english = i18n.load(LOCALES, "en")
        for code in [c for c in PROMISED if c != "en"]:
            catalogue = i18n.load(LOCALES, code)
            for key in ("shows.title", "tasks.stop", "workflow.done",
                        "workflow.not_ready", "editor.save",
                        "activity.transcribe.title"):
                self.assertNotEqual(catalogue.get(key), english.get(key),
                                    f"{code}/{key}")

    def test_a_substitution_is_preserved_in_every_language(self):
        """A dropped or renamed placeholder is a crash in that language only,
        which is the kind of bug nobody finds until a user reports it."""
        import re
        english = i18n.load(LOCALES, "en")
        for key in keys("en"):
            wanted = set(re.findall(r"\{(\w+)\}", english.get(key)))
            for code in [c for c in PROMISED if c != "en"]:
                got = set(re.findall(r"\{(\w+)\}",
                                     i18n.load(LOCALES, code).get(key)))
                self.assertEqual(got, wanted, f"{code}/{key}")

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


class TestReadingACatalogue(unittest.TestCase):
    def test_a_backslash_before_an_n_is_not_a_new_line(self):
        """An escaped backslash followed by `new` was read as a backslash,
        a line break and `ew`."""
        self.assertEqual(i18n._unescape(r"C:\\new"), r"C:\new")
        self.assertEqual(i18n._unescape(r"one\ntwo"), "one\ntwo")
        self.assertEqual(i18n._unescape(r"a \"word\""), 'a "word"')

    def test_a_stray_brace_shows_the_string_rather_than_raising(self):
        catalogue = i18n.Catalogue({"odd": "50} off for {name}"})
        self.assertEqual(catalogue.get("odd", name="you"),
                         "50} off for {name}")


if __name__ == "__main__":
    unittest.main()


#: Every bundled plugin that ships a catalogue, by its id. Found rather than
#: listed: this checked `local_publish` alone and named it in a constant, so a
#: fourth plugin was translated or not according to whether somebody
#: remembered to add a line here.
PLUGIN_LOCALES = {
    entry: os.path.join(ROOT, "plugins", entry, "locales")
    for entry in sorted(os.listdir(os.path.join(ROOT, "plugins")))
    if os.path.isdir(os.path.join(ROOT, "plugins", entry, "locales"))
}


class TestEveryPluginsOwnCatalogue(unittest.TestCase):
    """A plugin is translated independently of Podlibre, so its catalogue is
    checked the same way and in the same six languages."""

    def test_there_are_plugins_to_check(self):
        """The loop below would pass loudly and test nothing if the plugins
        moved and this stopped finding them."""
        self.assertTrue(PLUGIN_LOCALES)

    def keys(self, where: str, code: str) -> set[str]:
        with open(os.path.join(where, f"{code}.po"), encoding="utf-8") as h:
            return {k for k in re.findall(r'^msgid "([^"]*)"', h.read(), re.M) if k}

    def test_each_of_them_ships_all_six(self):
        for plugin, where in PLUGIN_LOCALES.items():
            for code in PROMISED:
                with self.subTest(plugin, code=code):
                    self.assertTrue(
                        os.path.isfile(os.path.join(where, f"{code}.po")))

    def test_every_language_offers_the_same_keys(self):
        for plugin, where in PLUGIN_LOCALES.items():
            english = self.keys(where, "en")
            for code in PROMISED:
                with self.subTest(plugin, code=code):
                    self.assertEqual(self.keys(where, code), english)

    def test_none_of_them_is_left_in_english(self):
        """A catalogue filled with the English strings would pass every count
        and every key check. The longest English string is the canary: a whole
        sentence, which no translation of it leaves untouched."""
        for plugin, where in PLUGIN_LOCALES.items():
            english = i18n.load(where, "en")
            canary = max(self.keys(where, "en"),
                         key=lambda key: len(english.get(key)))
            for code in [c for c in PROMISED if c != "en"]:
                with self.subTest(plugin, code=code, key=canary):
                    self.assertNotEqual(i18n.load(where, code).get(canary),
                                        english.get(canary))

    def test_the_substitutions_survive(self):
        for plugin, where in PLUGIN_LOCALES.items():
            english = i18n.load(where, "en")
            for key in self.keys(where, "en"):
                wanted = set(re.findall(r"\{(\w+)\}", english.get(key)))
                for code in PROMISED:
                    got = set(re.findall(r"\{(\w+)\}",
                                         i18n.load(where, code).get(key)))
                    with self.subTest(plugin, code=code, key=key):
                        self.assertEqual(got, wanted)
