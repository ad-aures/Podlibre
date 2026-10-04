"""Tests for :mod:`podlibre.manifest` — reading ``plugin.toml``.

Half of these are about error messages. A manifest is the first thing a plugin
author writes and the first thing that refuses to load, so every failure here
should name the plugin, the key, and what was expected. A test that only checks
*that* it raised would let those messages rot.

    python -m unittest discover -s tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import fields as F                                  # noqa: E402
from podlibre import workflow as W                                # noqa: E402
from podlibre.manifest import (API_VERSION, ManifestError,        # noqa: E402
                               Manifest, load, parse)

MINIMAL = """
[plugin]
id = "mood_tagger"
name = "Mood Tagger"
version = "0.1.0"
api = "1"
"""


def manifest(extra: str = "", **kw) -> Manifest:
    return parse(MINIMAL + extra, **kw)


class TestTheBasics(unittest.TestCase):
    def test_a_minimal_manifest_is_enough(self):
        m = manifest()
        self.assertEqual(m.id, "mood_tagger")
        self.assertEqual(m.name, "Mood Tagger")
        self.assertEqual(m.permissions.names, ())

    def test_broken_toml_says_so(self):
        with self.assertRaises(ManifestError) as caught:
            parse("[plugin\nid = 'x'")
        self.assertIn("not valid TOML", str(caught.exception))

    def test_a_missing_table_is_named(self):
        with self.assertRaises(ManifestError) as caught:
            parse("name = 'nope'")
        self.assertIn("[plugin]", str(caught.exception))

    def test_a_missing_key_is_named(self):
        with self.assertRaises(ManifestError) as caught:
            parse("[plugin]\nid = 'x'\nname = 'X'\napi = '1'")
        self.assertIn("version", str(caught.exception))

    def test_an_id_that_cannot_be_a_folder_name_is_refused(self):
        for bad in ("Mood Tagger", "mood-tagger", "MoodTagger", "mood.tagger"):
            with self.subTest(bad), self.assertRaises(ManifestError) as caught:
                parse(MINIMAL.replace("mood_tagger", bad))
            self.assertIn("folder name", str(caught.exception))

    def test_a_plugin_for_another_api_is_refused_not_hoped_at(self):
        with self.assertRaises(ManifestError) as caught:
            parse(MINIMAL.replace('api = "1"', 'api = "7"'))
        message = str(caught.exception)
        self.assertIn("plugin API 7", message)
        self.assertIn(API_VERSION, message)


class TestPermissions(unittest.TestCase):
    def test_what_is_not_asked_for_is_not_granted(self):
        self.assertEqual(manifest().permissions.names, ())

    def test_it_lists_what_the_user_will_be_shown(self):
        m = manifest("""
[permissions]
files = ["show"]
network = ["api.castopod.org"]
transcription = true
""")
        self.assertEqual(m.permissions.names,
                         ("files", "network", "transcription"))
        self.assertEqual(m.permissions.network, ("api.castopod.org",))

    def test_a_single_name_need_not_be_a_list(self):
        m = manifest('[permissions]\nnetwork = "example.com"')
        self.assertEqual(m.permissions.network, ("example.com",))

    def test_it_knows_what_leaves_the_machine(self):
        self.assertTrue(manifest('[permissions]\nnetwork = ["*"]')
                        .permissions.reaches_outside)
        self.assertFalse(manifest('[permissions]\naudio = true')
                         .permissions.reaches_outside)
        self.assertFalse(manifest('[permissions]\nllm = { local = ["summarise"] }')
                         .permissions.reaches_outside)

    def test_an_invented_permission_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest("[permissions]\nfilesystem = true")
        self.assertIn("filesystem", str(caught.exception))
        self.assertIn("permissions.md", str(caught.exception))

    def test_a_file_scope_outside_the_list_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[permissions]\nfiles = ["everything"]')
        self.assertIn("everything", str(caught.exception))

    def test_the_llm_table_shape_is_explained(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[permissions]\nllm = true')
        self.assertIn("local", str(caught.exception))

    def test_only_a_bundled_plugin_may_draw_its_own_widgets(self):
        source = MINIMAL + "[permissions]\nnative = true"
        with self.assertRaises(ManifestError) as caught:
            parse(source)
        self.assertIn("shipped with Podlibre", str(caught.exception))
        self.assertTrue(parse(source, bundled=True).permissions.native)


class TestActivities(unittest.TestCase):
    def test_an_activity_names_its_plugin_as_the_provider(self):
        m = manifest('[[activities]]\nid = "tag_mood"')
        self.assertEqual(m.activities[0].provides, ("mood_tagger",))

    def test_it_brings_its_own_strings(self):
        """Podlibre's catalogue holds no keys for an extension it never saw."""
        m = manifest('[[activities]]\nid = "tag_mood"',
                     translate=lambda key: {"activity.tag_mood.title": "Tag the mood"}
                     .get(key, key))
        self.assertEqual(m.activities[0].display_title(lambda k: "<core>"),
                         "Tag the mood")

    def test_it_lands_in_the_workflow(self):
        m = manifest('[[activities]]\nid = "tag_mood"\nphase = "enrich"')
        known = W.registry(m.activities)
        self.assertEqual(known["tag_mood"].phase, "enrich")

    def test_an_unknown_scope_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[activities]]\nid = "x"\nscope = "galaxy"')
        self.assertIn("galaxy", str(caught.exception))

    def test_an_unknown_phase_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[activities]]\nid = "x"\nphase = "whenever"')
        self.assertIn("whenever", str(caught.exception))

    def test_the_error_says_which_entry(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[activities]]\nid = "fine"\n\n[[activities]]\nphase = "edit"')
        self.assertIn("#2", str(caught.exception))


class TestSurfaces(unittest.TestCase):
    def test_a_screen_opens_from_one_of_its_own_activities(self):
        m = manifest('''
[[activities]]
id = "tag_mood"

[[surfaces]]
kind = "screen"
activity = "tag_mood"
view = "views/main.toml"
''')
        self.assertEqual(m.surfaces[0].kind, "screen")
        self.assertTrue(m.view_path(m.surfaces[0]).endswith("views/main.toml"))

    def test_a_screen_with_no_activity_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[surfaces]]\nkind = "screen"')
        self.assertIn("activity", str(caught.exception))

    def test_a_screen_cannot_claim_someone_else_s_activity(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[surfaces]]\nkind = "screen"\nactivity = "transcribe"')
        self.assertIn("not declared by this plugin", str(caught.exception))

    def test_an_invented_surface_kind_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[surfaces]]\nkind = "floating_window"')
        self.assertIn("floating_window", str(caught.exception))

    def test_a_field_editor_must_edit_a_field_it_declares(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[surfaces]]\nkind = "field_editor"\nfield = "title"')
        self.assertIn("does not declare", str(caught.exception))


class TestFields(unittest.TestCase):
    def test_a_field_is_owned_by_the_plugin_that_declares_it(self):
        m = manifest('[[fields]]\nkey = "episode_mood"\non = "episode"')
        self.assertEqual(m.fields[0].owner, "mood_tagger")

    def test_it_carries_where_it_goes_on_the_way_out(self):
        m = manifest('''
[[fields]]
key = "episode_mood"
on = "episode"
rss = "podcast:mood"
id3 = "TMOO"
''')
        self.assertEqual(m.fields[0].rss_tag, "podcast:mood")
        self.assertEqual(m.fields[0].id3_frame, "TMOO")

    def test_private_unless_it_says_otherwise(self):
        m = manifest('[[fields]]\nkey = "scratch"\non = "episode"')
        self.assertFalse(m.fields[0].shared)

    def test_a_choice_without_choices_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[fields]]\nkey = "m"\non = "episode"\ntype = "choice"')
        self.assertIn("choices", str(caught.exception))

    def test_an_unknown_type_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[fields]]\nkey = "m"\non = "episode"\ntype = "colour"')
        self.assertIn("colour", str(caught.exception))

    def test_the_same_field_twice_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            manifest('[[fields]]\nkey = "m"\non = "episode"\n\n'
                     '[[fields]]\nkey = "m"\non = "episode"')
        self.assertIn("twice", str(caught.exception))

    def test_the_same_key_on_a_show_and_an_episode_is_fine(self):
        """iTunes does exactly this; they are different fields."""
        m = manifest('[[fields]]\nkey = "m"\non = "episode"\n\n'
                     '[[fields]]\nkey = "m"\non = "show"')
        self.assertEqual(len(m.fields), 2)

    def test_its_fields_register_with_a_show(self):
        from podlibre.show import Show
        tmp = tempfile.mkdtemp(prefix="podlibre-mf-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        show = Show.create(os.path.join(tmp, "Show"), "Show")
        self.addCleanup(show.close)

        m = manifest('[[fields]]\nkey = "episode_mood"\non = "episode"\n'
                     'shared = true\nrss = "podcast:mood"')
        show.register_fields(m.fields)

        episode = show.add_episode("Pilot")
        show.set_field(F.EPISODE, episode.id, "episode_mood", "calm")
        self.assertEqual(show.field(F.EPISODE, episode.id, "episode_mood"), "calm")


class TestLoadingFromDisk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-plugin-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_it_reads_a_folder(self):
        with open(os.path.join(self.tmp, "plugin.toml"), "w", encoding="utf-8") as f:
            f.write(MINIMAL)
        m = load(self.tmp)
        self.assertEqual(m.id, "mood_tagger")
        self.assertEqual(m.directory, os.path.abspath(self.tmp))

    def test_a_folder_with_no_manifest_says_so(self):
        with self.assertRaises(ManifestError) as caught:
            load(self.tmp)
        self.assertIn("plugin.toml", str(caught.exception))


if __name__ == "__main__":
    unittest.main()


class TestItsOwnStrings(unittest.TestCase):
    """A plugin's activity is named from the plugin's catalogue, not Podlibre's.

    Loading a manifest without one leaves `activity.<id>.title` showing wherever
    the step appears -- the workflow, the plugins list, the command palette.
    """

    def test_a_manifest_read_with_a_catalogue_carries_real_names(self):
        from podlibre import i18n
        directory = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "plugins", "rss_import")
        catalogue = i18n.load(os.path.join(directory, "locales"))
        m = load(directory, bundled=True, translate=catalogue.get)
        title = m.activities[0].display_title(lambda key: key)
        self.assertEqual(title, "Import from RSS")
        self.assertNotIn("activity.", title)

    def test_the_application_reads_them_that_way(self):
        import inspect
        from podlibre import __main__ as entry
        source = inspect.getsource(entry.start_plugins)
        self.assertIn("translate=catalogue.get", source,
                      "start_plugins must pass the plugin's own catalogue")


class TestAPluginWithoutTranslations(unittest.TestCase):
    """Its activities must still have names a person can read.

    A catalogue that has not heard of a key hands the key back, which is a
    string and therefore passes every "did we get something?" test. Storing
    that made `activity.<id>.title` the activity's name for ever -- on the
    workflow, on the plugins screen, everywhere -- and writing a first plugin
    without translations is a completely normal thing to do.
    """

    MANIFEST = '''
        [plugin]
        id = "guests"
        name = "Guests"
        version = "0.1.0"
        api = "1"

        [[activities]]
        id = "note_guests"
        scope = "episode"
        phase = "enrich"
    '''

    def test_a_missing_title_becomes_a_readable_name(self):
        manifest = parse(self.MANIFEST, directory="/tmp/guests")
        activity, = manifest.activities
        self.assertEqual(activity.display_title(lambda key: key), "Note guests")

    def test_it_never_shows_the_key(self):
        manifest = parse(self.MANIFEST, directory="/tmp/guests")
        activity, = manifest.activities
        shown = activity.display_title(lambda key: key)
        self.assertNotIn("activity.", shown)
        self.assertNotIn(".title", shown)

    def test_a_catalogue_that_has_the_string_still_wins(self):
        words = {"activity.note_guests.title": "Who was on this episode"}
        manifest = parse(self.MANIFEST, directory="/tmp/guests",
                         translate=lambda key: words.get(key, key))
        activity, = manifest.activities
        self.assertEqual(activity.display_title(lambda key: key),
                         "Who was on this episode")

    def test_a_missing_hint_is_empty_rather_than_a_key(self):
        manifest = parse(self.MANIFEST, directory="/tmp/guests")
        activity, = manifest.activities
        self.assertEqual(activity.display_hint(lambda key: key), "")

    def test_readable_flattens_an_identifier(self):
        from podlibre.workflow import readable
        self.assertEqual(readable("import_show"), "Import show")
        self.assertEqual(readable("note-guests"), "Note guests")


class TestWhatAPluginNeedsAndLeaves(unittest.TestCase):
    """A plugin says which fields it needs and which it produces.

    That is what makes "waiting" computable, and what an automatic step waits
    for. A key naming nothing can never become ready, so it is caught here --
    where the author can still fix it -- rather than sitting in a stranger's
    workflow saying "waiting" for ever with nothing to wait for.
    """

    BASE = '''
        [plugin]
        id = "notes"
        name = "Notes"
        version = "0.1.0"
        api = "1"
    '''

    def manifest(self, activities: str, fields: str = ""):
        return parse(self.BASE + fields + activities, directory="/tmp/notes")

    def test_it_can_require_a_field_podlibre_ships(self):
        manifest = self.manifest('''
            [[activities]]
            id = "write_notes"
            requires = ["transcript"]
        ''')
        activity, = manifest.activities
        self.assertEqual(activity.requires, ("transcript",))

    def test_it_can_require_a_field_it_declares_itself(self):
        manifest = self.manifest('''
            [[activities]]
            id = "write_notes"
            requires = ["mood"]
        ''', '''
            [[fields]]
            key = "mood"
            on = "episode"
        ''')
        self.assertEqual(manifest.activities[0].requires, ("mood",))

    def test_a_field_nobody_defines_is_refused(self):
        with self.assertRaises(ManifestError) as caught:
            self.manifest('''
                [[activities]]
                id = "write_notes"
                requires = ["no_such_field"]
            ''')
        self.assertIn("no_such_field", str(caught.exception))

    def test_what_it_produces_is_checked_too(self):
        with self.assertRaises(ManifestError):
            self.manifest('''
                [[activities]]
                id = "write_notes"
                produces = ["invented"]
            ''')

    def test_a_string_instead_of_a_list_is_refused(self):
        """`requires = "transcript"` is a mistake worth naming."""
        with self.assertRaises(ManifestError) as caught:
            self.manifest('''
                [[activities]]
                id = "write_notes"
                requires = "transcript"
            ''')
        self.assertIn("list of field keys", str(caught.exception))

    def test_an_automatic_step_must_wait_for_something(self):
        """Otherwise it starts the instant the workflow is drawn, for ever."""
        with self.assertRaises(ManifestError) as caught:
            self.manifest('''
                [[activities]]
                id = "runs_itself"
                automatic = true
            ''')
        self.assertIn("nothing to wait for", str(caught.exception))

    def test_an_automatic_step_that_waits_is_allowed(self):
        manifest = self.manifest('''
            [[activities]]
            id = "runs_itself"
            automatic = true
            requires = ["transcript"]
        ''')
        self.assertTrue(manifest.activities[0].automatic)

    def test_declaring_none_of_it_is_still_fine(self):
        """Every plugin written before this keeps working."""
        manifest = self.manifest('''
            [[activities]]
            id = "plain"
        ''')
        activity, = manifest.activities
        self.assertEqual((activity.requires, activity.produces,
                          activity.automatic), ((), (), False))
