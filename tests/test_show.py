"""Tests for :mod:`podlibre.show` — the show file.

No window, no toolkit, no network: the model is plain Python over SQLite, and
these run in a fraction of a second.

    python -m unittest discover -s tests
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import fields as F
from podlibre import workflow as W                      # noqa: E402
from podlibre.schema import SCHEMA_VERSION            # noqa: E402
from podlibre.show import NotAShow, Show, ShowError, TooNew, slugify  # noqa: E402


class ShowTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dir = os.path.join(self.tmp, "Ondes Courtes")
        self.show = Show.create(self.dir, "Ondes Courtes")
        # Closes whichever show is open at the end, since a test may reopen it.
        self.addCleanup(lambda: self.show and self.show.close())

    def reopen(self) -> Show:
        """Close and open again, which is the only honest test of persistence."""
        self.show.close()
        self.show = Show.open(self.dir)
        return self.show


class TestSlugs(unittest.TestCase):
    def test_accents_are_folded_out(self):
        self.assertEqual(slugify("Le son du silence"), "le-son-du-silence")
        self.assertEqual(slugify("Hors-série : Radio Campus"),
                         "hors-serie-radio-campus")

    def test_something_unusable_falls_back(self):
        self.assertEqual(slugify("???", "episode"), "episode")
        self.assertEqual(slugify("", "episode"), "episode")


class TestCreating(ShowTestCase):
    def test_the_folder_holds_one_database_beside_the_audio(self):
        self.assertEqual(os.path.basename(Show.find_file(self.dir)),
                         "ondes-courtes.podlibre")
        self.assertTrue(os.path.isdir(os.path.join(self.dir, "episodes")))

    def test_a_second_show_in_one_folder_is_refused(self):
        with self.assertRaises(ShowError):
            Show.create(self.dir, "Another")

    def test_a_folder_with_no_show_is_not_a_show(self):
        with self.assertRaises(NotAShow):
            Show.open(self.tmp)

    def test_two_show_files_is_reported_not_guessed_at(self):
        shutil.copy(Show.find_file(self.dir),
                    os.path.join(self.dir, "other.podlibre"))
        with self.assertRaises(ShowError):
            Show.find_file(self.dir)

    def test_it_ships_both_vocabularies(self):
        owners = {d.owner for d in self.show.catalogue}
        self.assertEqual(owners, {F.OWNER_ITUNES, F.OWNER_PODCAST2})

    def test_podcasting_2_can_be_left_out(self):
        plain = Show.create(os.path.join(self.tmp, "Plain"), "Plain",
                            podcast2=False)
        self.addCleanup(plain.close)
        self.assertEqual({d.owner for d in plain.catalogue}, {F.OWNER_ITUNES})


class TestEpisodes(ShowTestCase):
    def test_an_episode_gets_a_folder_for_its_audio(self):
        episode = self.show.add_episode("Le son du silence")
        self.assertEqual(episode.directory,
                         os.path.join("episodes", "le-son-du-silence"))
        self.assertTrue(os.path.isdir(os.path.join(self.dir, episode.directory)))

    def test_the_path_is_relative_so_the_show_can_move(self):
        episode = self.show.add_episode("Pilot")
        self.assertFalse(os.path.isabs(episode.directory))

    def test_two_episodes_of_the_same_name_do_not_collide(self):
        first = self.show.add_episode("Pilot")
        second = self.show.add_episode("Pilot")
        self.assertEqual(first.slug, "pilot")
        self.assertEqual(second.slug, "pilot-2")

    def test_they_come_back_in_order(self):
        for title in ("One", "Two", "Three"):
            self.show.add_episode(title)
        self.assertEqual([e.title for e in self.reopen().episodes()],
                         ["One", "Two", "Three"])

    def test_removing_one_leaves_its_audio_alone(self):
        episode = self.show.add_episode("Pilot")
        audio = os.path.join(self.dir, episode.directory, "camille.wav")
        open(audio, "wb").close()

        self.show.remove_episode(episode.id)

        self.assertEqual(self.show.episodes(), [])
        self.assertTrue(os.path.isfile(audio),
                        "hours of recording must not vanish with a list entry")

    def test_what_was_said_about_it_goes_with_it(self):
        """SQLite hands a deleted episode's id to the next one made, so what
        stayed behind became the new episode's: its description, its guid,
        and the steps ticked off for it."""
        gone = self.show.add_episode("Pilote")
        self.show.set_field(F.EPISODE, gone.id, "description", "The first one")
        self.show.mark(W.SCOPE_EPISODE, gone.id, "filter_audio")
        self.show.remove_episode(gone.id)

        fresh = self.show.add_episode("Le son du silence")

        self.assertEqual(self.show.all_fields(F.EPISODE, fresh.id),
                         {"title": "Le son du silence"})
        self.assertEqual(self.show.marks(W.SCOPE_EPISODE, fresh.id), set())

    def test_and_the_shows_own_fields_stay(self):
        """The show is id 1 and so is the first episode."""
        self.show.set_show_field("description", "Short waves")
        self.show.mark(W.SCOPE_SHOW, 1, "publish_show")
        episode = self.show.add_episode("Pilote")
        self.show.remove_episode(episode.id)

        self.assertEqual(self.show.show_field("description"), "Short waves")
        self.assertEqual(self.show.marks(W.SCOPE_SHOW, 1), {"publish_show"})


class TestAShowMadeOnWindows(ShowTestCase):
    def test_an_episodes_folder_is_spelled_the_way_every_system_reads(self):
        """A backslash stored in a show made on Windows is part of a file
        name everywhere else, and the audio was not found."""
        import ntpath
        from unittest import mock

        episode = self.show.add_episode("Pilote")
        with mock.patch("podlibre.show.os.path", ntpath):
            self.assertEqual(episode.directory, "episodes/pilote")


class TestPuttingAudioOnAnEpisode(ShowTestCase):
    """The clip tables were in the schema from the first version with nothing
    able to write to them, so audio on disk was audio the workflow could not
    see: `import_audio` stayed undone, the filters had nothing to work
    through, and an exporter had nothing to mix."""

    def setUp(self):
        super().setUp()
        self.episode = self.show.add_episode("One")

    def test_a_clip_makes_the_episode_have_audio(self):
        self.show.add_clip(self.episode.id, "episodes/one/take.wav", 61_000)
        counts = self.show.counts(self.episode.id)
        self.assertEqual((counts["tracks"], counts["clips"]), (1, 1))

    def test_it_comes_back_with_a_path_inside_the_show(self):
        self.show.add_clip(self.episode.id, "episodes/one/take.wav", 61_000)
        clip, = self.show.clips(self.episode.id)
        self.assertEqual(clip.source, "episodes/one/take.wav")
        self.assertTrue(clip.path.startswith(self.dir))
        self.assertEqual(clip.duration_ms, 61_000)

    def test_a_second_clip_joins_the_same_track(self):
        """One recording per episode is the ordinary case; a second piece of
        audio should not invent a second track for itself."""
        self.show.add_clip(self.episode.id, "a.wav", 1000)
        self.show.add_clip(self.episode.id, "b.wav", 1000, start_ms=1000)
        counts = self.show.counts(self.episode.id)
        self.assertEqual((counts["tracks"], counts["clips"]), (1, 2))

    def test_it_survives_closing_the_show(self):
        self.show.add_clip(self.episode.id, "take.wav", 1000)
        self.assertEqual(len(self.reopen().clips(self.episode.id)), 1)

    def test_a_clip_can_be_given_another_place_and_length(self):
        """What trimming one needs: the file got shorter, and whatever
        follows it moves up."""
        first = self.show.add_clip(self.episode.id, "a.wav", 10_000)
        second = self.show.add_clip(self.episode.id, "b.wav", 5000,
                                    start_ms=10_000)
        self.show.set_clip_span(first, start_ms=0, duration_ms=8000)
        self.show.set_clip_span(second, start_ms=8000, duration_ms=5000)
        self.assertEqual(
            [(clip.start_ms, clip.duration_ms)
             for clip in self.reopen().clips(self.episode.id)],
            [(0, 8000), (8000, 5000)])

    def test_and_not_a_length_of_nothing_or_a_place_before_the_start(self):
        clip = self.show.add_clip(self.episode.id, "a.wav", 10_000)
        for start_ms, duration_ms in ((0, 0), (-1, 1000)):
            with self.assertRaises(ShowError):
                self.show.set_clip_span(clip, start_ms=start_ms,
                                        duration_ms=duration_ms)
        with self.assertRaises(ShowError):
            self.show.set_clip_span(clip + 1, start_ms=0, duration_ms=1000)

    def test_the_workflow_calls_the_step_done(self):
        """`import_audio` is complete when the episode has audio, which is
        asked of the data rather than read from a flag."""
        context = W.Context(self.show, self.episode.id)
        step = W.builtin_registry()["import_audio"]
        self.assertFalse(step.is_complete(context))
        self.show.add_clip(self.episode.id, "take.wav", 1000)
        context.invalidate()
        self.assertTrue(step.is_complete(context))

    def test_a_clip_remembers_the_recording_it_was_given(self):
        """A filter points the clip at a copy it made. Which file the copy
        was made from was written nowhere, so the recording could not be
        filtered again or deleted with the clip."""
        clip_id = self.show.add_clip(self.episode.id, "one/take.wav", 1000)
        self.show.set_clip_source(clip_id, "one/take.filtered.wav")
        clip, = self.reopen().clips(self.episode.id)
        self.assertEqual(clip.source, "one/take.filtered.wav")
        self.assertEqual(clip.original, "one/take.wav")
        self.assertEqual(clip.original_path,
                         os.path.join(self.dir, "one/take.wav"))

    def test_a_clip_can_be_taken_off_again(self):
        """`add_clip` was the only way audio became part of an episode, and
        it had no way back: a recording imported by mistake could be added to
        and never taken away."""
        clip_id = self.show.add_clip(self.episode.id, "take.wav", 1000)
        self.show.remove_clip(clip_id)
        self.assertEqual(self.show.clips(self.episode.id), [])
        self.assertFalse(
            W.builtin_registry()["import_audio"].is_complete(
                W.Context(self.show, self.episode.id)))

    def test_the_track_stays_for_the_next_one(self):
        clip_id = self.show.add_clip(self.episode.id, "take.wav", 1000)
        self.show.remove_clip(clip_id)
        self.show.add_clip(self.episode.id, "another.wav", 1000)
        self.assertEqual(self.show.counts(self.episode.id)["tracks"], 1)

    def test_taking_off_one_that_is_not_there_is_an_error(self):
        with self.assertRaises(ShowError):
            self.show.remove_clip(9999)

    def test_an_episode_that_is_not_there_is_an_error(self):
        with self.assertRaises(ShowError):
            self.show.add_clip(9999, "take.wav", 1000)

    def test_and_so_is_audio_of_no_length(self):
        """A clip of no length reads as audio everywhere and plays as none."""
        with self.assertRaises(ShowError):
            self.show.add_clip(self.episode.id, "take.wav", 0)


class TestFields(ShowTestCase):
    def setUp(self):
        super().setUp()
        self.episode = self.show.add_episode("Le son du silence")

    def test_a_key_means_different_things_on_a_show_and_an_episode(self):
        """iTunes reuses names deliberately; they are not the same field."""
        self.show.set_show_field("explicit", False)
        self.show.set_field(F.EPISODE, self.episode.id, "explicit", True)
        self.assertIs(self.show.show_field("explicit"), False)
        self.assertIs(self.show.field(F.EPISODE, self.episode.id, "explicit"), True)

    def test_a_hot_field_lives_in_a_column_but_reads_the_same(self):
        definition = self.show.catalogue.require(F.EPISODE, "title")
        self.assertEqual(definition.stored, "episode.title")
        self.show.set_field(F.EPISODE, self.episode.id, "title", "Renamed")
        self.assertEqual(self.show.field(F.EPISODE, self.episode.id, "title"),
                         "Renamed")
        self.assertEqual(self.show.episode(self.episode.id).title, "Renamed")

    def test_types_survive_a_round_trip(self):
        values = {"duration": 2284, "person": ["Camille", "Invite"],
                  "episode_type": "full", "explicit": True}
        for key, value in values.items():
            self.show.set_field(F.EPISODE, self.episode.id, key, value)
        self.reopen()
        for key, value in values.items():
            self.assertEqual(self.show.field(F.EPISODE, self.episode.id, key),
                             value, key)

    def test_a_choice_is_held_to_its_choices(self):
        with self.assertRaises(ValueError):
            self.show.set_field(F.EPISODE, self.episode.id, "episode_type", "nope")

    def test_an_unknown_field_is_an_error_not_a_silent_write(self):
        with self.assertRaises(KeyError):
            self.show.set_field(F.EPISODE, self.episode.id, "invented", "x")

    def test_clearing_a_field_removes_it(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "Something")
        self.show.set_field(F.EPISODE, self.episode.id, "summary", None)
        self.assertIsNone(self.show.field(F.EPISODE, self.episode.id, "summary"))
        self.assertNotIn("summary", self.show.all_fields(F.EPISODE, self.episode.id))

    def test_what_a_directory_demands_survives_reopening(self):
        """It has no column: the rules come from the build that opens the file,
        so a show made last year is held to this year's."""
        self.reopen()
        self.assertTrue(self.show.catalogue.require(F.SHOW, "title").required)
        self.assertTrue(
            self.show.catalogue.require(F.SHOW, "category").required)
        self.assertTrue(
            self.show.catalogue.require(F.EPISODE, "title").required)
        self.assertFalse(self.show.catalogue.require(F.SHOW, "link").required)
        self.assertFalse(
            self.show.catalogue.require(F.EPISODE, "season").required)

    def test_all_fields_skips_the_empty_ones(self):
        self.show.set_field(F.EPISODE, self.episode.id, "season", 2)
        got = self.show.all_fields(F.EPISODE, self.episode.id)
        self.assertEqual(got, {"title": "Le son du silence", "season": 2})


class TestAValueThatIsNotWhatItsFieldSays(ShowTestCase):
    """A show file can be written by hand, or by a later version."""

    def damaged(self):
        episode = self.show.add_episode("Pilote")
        self.show.set_field(F.EPISODE, episode.id, "season", 2)
        with self.show._write() as db:
            db.execute("UPDATE field_value SET value = 'two' "
                       "WHERE key = 'season'")
        return episode

    def test_it_comes_back_as_the_text_rather_than_raising(self):
        episode = self.damaged()
        self.assertEqual(self.show.field(F.EPISODE, episode.id, "season"),
                         "two")

    def test_and_does_not_stop_the_rest_being_read(self):
        episode = self.damaged()
        self.assertEqual(self.show.all_fields(F.EPISODE, episode.id),
                         {"title": "Pilote", "season": "two"})

    def test_writing_one_is_still_refused(self):
        episode = self.show.add_episode("Pilote")
        with self.assertRaises(ValueError):
            self.show.set_field(F.EPISODE, episode.id, "season", "two")


class TestGlancingAtAShowWithoutOpeningIt(ShowTestCase):
    """The home page draws a card per podcast and has to know what is in
    each one. Opening six shows to find out would migrate six files as a
    side effect of drawing a page, which is a surprising thing for a page
    to do."""

    def test_a_new_show_has_a_name_and_nothing_else(self):
        glance = Show.glance(self.dir)
        self.assertEqual(glance.title, "Ondes Courtes")
        self.assertEqual(glance.description, "")
        self.assertEqual(glance.image, "")
        self.assertEqual(glance.episodes, 0)
        self.assertEqual(glance.latest, "")
        self.assertIsNone(glance.latest_id)

    def test_it_says_what_the_show_says_about_itself(self):
        self.show.set_show_field("description", "Half an hour about radio.")
        self.assertEqual(Show.glance(self.dir).description,
                         "Half an hour about radio.")

    def test_it_counts_the_episodes_and_names_the_last_of_them(self):
        """The last in the order the episode list itself uses, so the card
        and the list agree on which one is the latest."""
        self.show.add_episode("Pilot")
        last = self.show.add_episode("Le son du silence")
        glance = Show.glance(self.dir)
        self.assertEqual(glance.episodes, 2)
        self.assertEqual(glance.latest, "Le son du silence")
        self.assertEqual(glance.latest_id, last.id)

    def test_a_picture_of_its_own_comes_back_as_it_was_stored(self):
        self.show.set_show_field("image", "/pictures/cover.png")
        self.assertEqual(Show.glance(self.dir).image, "/pictures/cover.png")

    def test_a_relative_one_is_read_against_the_show_folder(self):
        """A podcast is a folder, and a cover kept inside it travels with
        it: the path alone would be read against wherever Podlibre was
        started from."""
        self.show.set_show_field("image", "cover.png")
        self.assertEqual(Show.glance(self.dir).image,
                         os.path.join(self.dir, "cover.png"))

    def test_a_url_is_left_alone(self):
        """`itunes:image` is a URL in a feed, so an imported show carries
        one; joining it to a folder would make nonsense of it."""
        self.show.set_show_field("image", "https://example.org/cover.png")
        self.assertEqual(Show.glance(self.dir).image,
                         "https://example.org/cover.png")

    def test_it_says_whether_the_file_is_this_build_s(self):
        """So that a caller wanting more than a glance knows whether
        opening the show would migrate it."""
        self.assertTrue(Show.glance(self.dir).current)

    def test_a_folder_that_holds_no_show_is_not_an_error(self):
        self.assertIsNone(Show.glance(self.tmp))

    def test_nor_is_a_folder_that_holds_two(self):
        """A sync tool's conflicted copy beside the original. Opening it is
        refused, and a listing that raised took the window down with it."""
        shutil.copy(Show.find_file(self.dir),
                    os.path.join(self.dir, "conflicted-copy.podlibre"))
        self.assertIsNone(Show.glance(self.dir))
        self.assertEqual(Show.title_of(self.dir), "")

    def test_a_folder_named_like_a_question_is_still_read(self):
        """The file is opened by URI, where `#` and `?` end the path."""
        for name in ("Q&A #1", "what? now"):
            with self.subTest(name=name):
                directory = os.path.join(self.tmp, name)
                Show.create(directory, name).close()
                self.assertEqual(Show.title_of(directory), name)
                self.assertEqual(Show.glance(directory).title, name)


class TestWhatAFeedCannotBePublishedWithout(ShowTestCase):
    """The fields a directory refuses a feed over, asked of the show.

    Read from the data rather than remembered: whether a podcast is ready to
    publish is a question with an answer, and a flag saying it was ready
    would go on saying so after the description was deleted.
    """

    def test_a_new_show_knows_what_it_is_short_of(self):
        missing = [d.key for d in self.show.missing_required(F.SHOW)]
        self.assertEqual(set(missing),
                         {"description", "language", "image", "category"})
        self.assertNotIn("title", missing, "a show is created with a title")

    def test_filling_one_in_takes_it_off_the_list(self):
        self.show.set_show_field("language", "fr")
        self.assertNotIn("language",
                         [d.key for d in self.show.missing_required(F.SHOW)])

    def test_an_empty_list_of_categories_is_still_missing(self):
        """A `list` field is empty when it holds no values, not when it is
        None: picking a category and unpicking it leaves `[]`."""
        self.show.set_show_field("category", [])
        self.assertIn("category",
                      [d.key for d in self.show.missing_required(F.SHOW)])

    def test_an_unticked_box_is_an_answer_and_not_a_gap(self):
        """`itunes:explicit` is required and is written either way, so asking
        the user to fill it in would be asking them to agree with it."""
        self.assertNotIn("explicit",
                         [d.key for d in self.show.missing_required(F.SHOW)])

    def test_an_episode_is_asked_the_same_question(self):
        episode = self.show.add_episode("Le son du silence")
        self.assertEqual(self.show.missing_required(F.EPISODE, episode.id), [])
        self.show.set_field(F.EPISODE, episode.id, "title", "")
        self.assertEqual([d.key for d in
                          self.show.missing_required(F.EPISODE, episode.id)],
                         ["title"])

    def test_the_categories_are_apples_own(self):
        """A category spelled anything but Apple's way is a category no
        directory matches, so the vocabulary travels with the field."""
        definition = self.show.catalogue.require(F.SHOW, "category")
        self.assertEqual(definition.choices, F.APPLE_CATEGORIES)
        self.assertIn("Society & Culture > Documentary", definition.choices)
        self.assertEqual(
            len([c for c in F.APPLE_CATEGORIES if F.SUBCATEGORY not in c]), 19,
            "Apple publishes nineteen top-level categories")


class TestPluginFields(ShowTestCase):
    def test_a_plugin_adds_a_field_without_a_release(self):
        self.show.register_fields([F.FieldDef(
            key="episode_mood", target=F.EPISODE, type="choice",
            choices=("calm", "urgent"), owner="mood_tagger",
            rss_tag="podcast:mood")])
        episode = self.show.add_episode("Pilot")
        self.show.set_field(F.EPISODE, episode.id, "episode_mood", "calm")
        self.assertEqual(self.reopen().field(F.EPISODE, 1, "episode_mood"), "calm")

    def test_a_shared_field_is_readable_by_anyone(self):
        """One plugin declares it, another reads it, neither knows the other."""
        self.show.register_fields([F.FieldDef(
            key="notes_html", target=F.EPISODE, type="html",
            owner="shownotes_writer", shared=True)])
        episode = self.show.add_episode("Pilot")
        self.show.set_field(F.EPISODE, episode.id, "notes_html", "<p>Hi</p>")

        publisher_view = self.show.all_fields(F.EPISODE, episode.id)
        self.assertEqual(publisher_view["notes_html"], "<p>Hi</p>")

    def test_a_plugin_cannot_shadow_another_owner_s_field(self):
        with self.assertRaises(ValueError):
            self.show.register_fields([F.FieldDef(
                key="title", target=F.EPISODE, owner="impostor")])

    def test_an_exporter_emits_a_field_it_never_heard_of(self):
        """Definitions carry their own tag, so export walks the catalogue."""
        self.show.register_fields([F.FieldDef(
            key="episode_mood", target=F.EPISODE, owner="mood_tagger",
            rss_tag="podcast:mood")])
        tags = {d.rss_tag for d in self.show.catalogue.exportable(F.EPISODE)}
        self.assertIn("podcast:mood", tags)



class TestAShowMadeByAnEarlierBuild(ShowTestCase):
    """The catalogue is written into the show file, once, when it is made.

    So everything Podlibre has shipped since is invisible in a show made
    before it -- which is how a show could go on offering a line to type a
    category into after the list to pick from had been written.
    """

    def as_it_was(self, statements) -> None:
        """Edit the show file the way an older build would have left it."""
        path = Show.find_file(self.dir)
        self.show.close()
        db = sqlite3.connect(path)
        with db:
            for statement in statements:
                db.execute(statement)
        db.close()
        self.show = Show.open(self.dir)

    def test_a_field_that_has_gained_a_list_gains_it_here(self):
        self.as_it_was(["UPDATE field_def SET choices = NULL "
                        "WHERE key = 'category'"])
        definition = self.show.catalogue.require(F.SHOW, "category")
        self.assertEqual(definition.choices, F.APPLE_CATEGORIES)

    def test_a_field_this_build_no_longer_has_goes(self):
        self.as_it_was(["INSERT INTO field_def (key, target, type, owner, "
                        "shared) VALUES ('location', 'show', 'text', "
                        "'podcast2', 1)"])
        self.assertIsNone(self.show.catalogue.get(F.SHOW, "location"))

    def test_and_so_does_what_it_held(self):
        """Stated rather than discovered: the schema cascades."""
        self.as_it_was(["INSERT INTO field_def (key, target, type, owner, "
                        "shared) VALUES ('location', 'show', 'text', "
                        "'podcast2', 1)",
                        "INSERT INTO field_value (key, target, target_id, "
                        "value) VALUES ('location', 'show', 1, 'Brest')"])
        left = self.show._db.execute(
            "SELECT COUNT(*) FROM field_value WHERE key = 'location'").fetchone()
        self.assertEqual(left[0], 0)

    def test_opened_only_to_be_read_it_is_left_as_it_was(self):
        """What a page listing podcasts does: it must not rewrite them, and
        this one would lose what a newer build wrote into it."""
        self.as_it_was(["INSERT INTO field_def (key, target, type, owner, "
                        "shared) VALUES ('location', 'show', 'text', "
                        "'podcast2', 1)",
                        "INSERT INTO field_value (key, target, target_id, "
                        "value) VALUES ('location', 'show', 1, 'Brest')"])
        # `as_it_was` opened it properly, which is what takes the field out.
        self.show.close()
        db = sqlite3.connect(Show.find_file(self.dir))
        with db:
            db.execute("INSERT INTO field_def (key, target, type, owner, "
                       "shared) VALUES ('location', 'show', 'text', "
                       "'podcast2', 1)")
            db.execute("INSERT INTO field_value (key, target, target_id, "
                       "value) VALUES ('location', 'show', 1, 'Brest')")
        db.close()

        self.show = Show.open(self.dir, reading=True)

        self.assertEqual(self.show.show_field("location"), "Brest")

    def test_a_plugins_own_field_is_not_touched(self):
        self.show.register_fields([F.FieldDef(
            key="episode_mood", target=F.EPISODE, owner="mood_tagger")])
        self.assertIsNotNone(self.reopen().catalogue.get(F.EPISODE,
                                                         "episode_mood"))

    def test_a_show_that_refused_the_extended_layer_is_not_given_one(self):
        self.show.close()
        plain = os.path.join(self.tmp, "Plain")
        self.show = Show.create(plain, "Plain", podcast2=False)
        self.show.close()
        self.show = Show.open(plain)
        self.assertEqual([d.key for d in self.show.catalogue
                          if d.owner == F.OWNER_PODCAST2], [])

    def test_a_show_that_is_already_right_is_not_written_to(self):
        """Opening a show must not be a change to it.

        `as_it_was` opens the show again, and the catalogue it finds is this
        build's own -- so the stamp an edit would have moved stays put.
        """
        self.as_it_was(["UPDATE show SET updated_at = "
                        "'1999-01-01T00:00:00+00:00'"])
        self.assertEqual(
            self.show._db.execute("SELECT updated_at FROM show").fetchone()[0],
            "1999-01-01T00:00:00+00:00")


class TestDurability(ShowTestCase):
    def test_a_newer_file_is_refused_rather_than_damaged(self):
        path = Show.find_file(self.dir)
        self.show.close()
        db = sqlite3.connect(path)
        with db:
            db.execute("UPDATE schema_version SET version = 99")
        db.close()
        with self.assertRaises(TooNew):
            Show.open(self.dir)
        self.show = None

    def test_a_failed_change_leaves_nothing_behind(self):
        episode = self.show.add_episode("Pilot")
        before = self.show.all_fields(F.EPISODE, episode.id)
        with self.assertRaises(ValueError):
            self.show.set_field(F.EPISODE, episode.id, "episode_type", "nope")
        self.assertEqual(self.show.all_fields(F.EPISODE, episode.id), before)

    def test_the_whole_show_moves_with_its_folder(self):
        episode = self.show.add_episode("Le son du silence")
        self.show.set_field(F.EPISODE, episode.id, "summary", "A quiet room")
        self.show.close()

        moved = os.path.join(self.tmp, "Somewhere Else")
        shutil.move(self.dir, moved)

        self.show = Show.open(moved)
        self.assertEqual(self.show.field(F.EPISODE, 1, "summary"), "A quiet room")
        self.assertEqual(self.show.episodes()[0].directory,
                         os.path.join("episodes", "le-son-du-silence"))


if __name__ == "__main__":
    unittest.main()


class TestFromSeveralThreads(ShowTestCase):
    """A show is written from whichever thread is asking.

    The window reads on the main one; each plugin's calls arrive on the thread
    that waits for that plugin. SQLite refuses a connection used from a thread
    other than the one that opened it, which showed up as an import that simply
    never finished.
    """

    def run_in_thread(self, work):
        import threading
        failures = []

        def attempt():
            try:
                work()
            except Exception as exc:                        # noqa: BLE001
                failures.append(f"{type(exc).__name__}: {exc}")

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join(timeout=10)
        return failures

    def test_another_thread_can_write(self):
        self.assertEqual(
            self.run_in_thread(lambda: self.show.add_episode("Elsewhere")), [])
        self.assertEqual([e.title for e in self.show.episodes()], ["Elsewhere"])

    def test_another_thread_can_set_a_field(self):
        episode = self.show.add_episode("Pilot")
        failures = self.run_in_thread(
            lambda: self.show.set_field(F.EPISODE, episode.id, "summary", "x"))
        self.assertEqual(failures, [])
        self.assertEqual(self.show.field(F.EPISODE, episode.id, "summary"), "x")

    def write_from_many_threads(self, count: int = 12):
        """Add *count* episodes at once, reporting what each thread got.

        join() does not re-raise, so a thread that died takes its exception with
        it. Collecting them is the whole point: this test passed for a while
        over a bug that was raising in half the threads.
        """
        import threading
        handed_back, failures = [], []

        def attempt(n):
            try:
                handed_back.append(self.show.add_episode(f"#{n}").id)
            except Exception as exc:                        # noqa: BLE001
                failures.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=attempt, args=(n,))
                   for n in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        return handed_back, failures

    def test_many_threads_writing_do_not_corrupt_it(self):
        handed_back, failures = self.write_from_many_threads()
        self.assertEqual(failures, [])
        self.assertEqual(len(self.show.episodes()), 12)
        self.assertEqual(len({e.slug for e in self.show.episodes()}), 12)

    def test_every_thread_is_told_the_truth_about_what_it_wrote(self):
        """The episode handed back must be the one that was stored.

        A statement left live on the connection could be reset by another
        thread's query before the first had read its row, so a caller got no
        row, a row with no id, or a row from somebody else's query. It failed
        about one run in three, which is the worst frequency there is.
        """
        handed_back, failures = self.write_from_many_threads()
        self.assertEqual(failures, [])
        self.assertNotIn(None, handed_back, "an episode came back with no id")
        self.assertEqual(sorted(handed_back),
                         sorted(e.id for e in self.show.episodes()))

    def test_reading_while_another_thread_writes_returns_whole_rows(self):
        """A reader must never see a row assembled from another query."""
        import threading
        episode = self.show.add_episode("Pilot")
        wrong = []
        stop = threading.Event()

        def read():
            while not stop.is_set():
                try:
                    if self.show.episode(episode.id).title != "Pilot":
                        wrong.append("a row from a different query")
                except Exception as exc:                    # noqa: BLE001
                    wrong.append(f"{type(exc).__name__}: {exc}")

        reader = threading.Thread(target=read)
        reader.start()
        try:
            for n in range(40):
                self.show.add_episode(f"while reading {n}")
        finally:
            stop.set()
            reader.join(timeout=10)
        self.assertEqual(wrong, [])


class TestFindingAnEpisode(ShowTestCase):
    """What the command palette searches.

    Scored with the same matcher as commands, deliberately: one list that
    answered the same letters two different ways would be worse than no
    episodes in it at all.
    """

    def add(self, *titles):
        import time
        for title in titles:
            self.show.add_episode(title)
            time.sleep(0.01)        # distinct updated_at, so recency is testable

    def titles(self, query="", **kw):
        return [e.title for e in self.show.find_episodes(query, **kw)]

    def test_no_query_offers_the_most_recent_first(self):
        """What you were working on five minutes ago is what you want."""
        self.add("First", "Second", "Third")
        self.assertEqual(self.titles()[0], "Third")

    def test_a_title_is_found_by_part_of_it(self):
        self.add("Le son du silence", "Micros de poche")
        self.assertEqual(self.titles("micros"), ["Micros de poche"])

    def test_matching_ignores_case(self):
        self.add("Le son du silence")
        self.assertEqual(self.titles("SILENCE"), ["Le son du silence"])

    def test_letters_in_order_are_enough(self):
        """The same subsequence rule the command palette uses."""
        self.add("Le son du silence")
        self.assertEqual(self.titles("lsds"), ["Le son du silence"])

    def test_something_that_matches_nothing_returns_nothing(self):
        self.add("Le son du silence")
        self.assertEqual(self.titles("zzzz"), [])

    def test_a_word_start_is_offered_before_a_word_middle(self):
        self.add("Interviewing", "The long interview")
        self.assertEqual(self.titles("inter")[0], "Interviewing")

    def test_the_limit_is_respected(self):
        self.add(*[f"Episode {n}" for n in range(12)])
        self.assertEqual(len(self.show.find_episodes("", limit=4)), 4)

    def test_an_empty_show_offers_nothing(self):
        self.assertEqual(self.titles(), [])


class TestTheFirstMigration(ShowTestCase):
    """An older file must become a current one, exactly.

    The failure it guards against is the quiet one: a migrated file that
    differs from a fresh one in some small way, so the people who have used
    Podlibre longest are the only ones who hit the bug.
    """

    def older(self, where: str, version: int) -> None:
        """A file as that version left it: before 3 a clip knows only its
        source, before 2 there is no bookmark table."""
        show = Show.create(where, "Ondes Courtes")
        show.set_show_field("author", "Camille Roux")
        episode = show.add_episode("Le son du silence")
        show.set_field(F.EPISODE, episode.id, "summary", "A quiet room.")
        show.add_clip(episode.id, "one/take.filtered.wav", 1000)
        with show._write() as db:
            db.execute("ALTER TABLE clip DROP COLUMN original")
            if version < 2:
                db.execute("DROP INDEX idx_bookmark_ep")
                db.execute("DROP TABLE bookmark")
            db.execute("UPDATE schema_version SET version = ?", (version,))
        show.close()

    @staticmethod
    def shape(show) -> set:
        """Every table and index in the file, as normalised SQL."""
        return {" ".join((row[0] or "").split())
                for row in show._db.execute(
                    "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL")}

    def test_a_migration_that_fails_leaves_the_file_as_it_was(self):
        """All of it or none of it: half a migration left a table behind
        with the version unmoved, and every later open ran into the table."""
        from unittest import mock
        from podlibre import schema

        where = os.path.join(self.tmp, "Old")
        self.older(where, 1)
        broken = {2: schema.MIGRATIONS[2] + "CREATE TABLE show (id INTEGER);"}
        with mock.patch.dict("podlibre.show.MIGRATIONS", broken):
            with self.assertRaises(sqlite3.Error):
                Show.open(where)

        with Show.open(where) as show:
            self.assertEqual(show.title, "Ondes Courtes")

    def test_an_old_file_opens(self):
        where = os.path.join(self.tmp, "Old")
        self.older(where, 1)
        with Show.open(where) as show:
            self.assertEqual(show.title, "Ondes Courtes")

    def test_it_is_brought_to_the_current_version(self):
        where = os.path.join(self.tmp, "Old")
        self.older(where, 1)
        with Show.open(where) as show:
            version = show._db.execute(
                "SELECT version FROM schema_version").fetchone()[0]
            self.assertEqual(version, SCHEMA_VERSION)

    def test_nothing_in_it_is_lost(self):
        where = os.path.join(self.tmp, "Old")
        self.older(where, 1)
        with Show.open(where) as show:
            self.assertEqual(show.show_field("author"), "Camille Roux")
            episode, = show.episodes()
            self.assertEqual(episode.title, "Le son du silence")
            self.assertEqual(show.field(F.EPISODE, episode.id, "summary"),
                             "A quiet room.")

    def test_the_new_table_works_afterwards(self):
        where = os.path.join(self.tmp, "Old")
        self.older(where, 1)
        with Show.open(where) as show:
            episode, = show.episodes()
            show.add_bookmark(episode.id, "Pickup to re-record", at_ms=92_000)
            self.assertEqual([b.label for b in show.bookmarks()],
                             ["Pickup to re-record"])

    def test_a_migrated_file_matches_a_fresh_one(self):
        """The test that makes the rest of them worth anything."""
        with Show.create(os.path.join(self.tmp, "New"), "New") as fresh:
            for version in range(1, SCHEMA_VERSION):
                old = os.path.join(self.tmp, f"Old {version}")
                self.older(old, version)
                with self.subTest(version=version), \
                        Show.open(old) as migrated:
                    missing = self.shape(fresh) - self.shape(migrated)
                    extra = self.shape(migrated) - self.shape(fresh)
                    self.assertEqual(missing, set(),
                                     "the migration did not create these")
                    self.assertEqual(extra, set(),
                                     "the migration created these spuriously")

    def test_a_clip_from_before_keeps_its_audio(self):
        where = os.path.join(self.tmp, "Two")
        self.older(where, 2)
        with Show.open(where) as show:
            episode, = show.episodes()
            clip, = show.clips(episode.id)
            self.assertEqual(clip.source, "one/take.filtered.wav")
            # Nothing says what it was made from, so it is its own.
            self.assertEqual(clip.original, "one/take.filtered.wav")

    def test_a_file_from_the_future_is_refused_rather_than_damaged(self):
        where = os.path.join(self.tmp, "Future")
        show = Show.create(where, "Future")
        with show._write() as db:
            db.execute("UPDATE schema_version SET version = ?",
                       (SCHEMA_VERSION + 5,))
        show.close()
        with self.assertRaises(TooNew):
            Show.open(where)


class TestTheShowsOwnWorkflow(ShowTestCase):
    """A workflow is how *this podcast* is made, so it lives in the show file.

    Copy the folder to another machine and the way of working goes with it,
    the same as the episodes and the fields do. `workflow_state` has been in
    the schema since the first version waiting for this, so nothing migrates.
    """

    def test_a_new_show_uses_a_shipped_workflow(self):
        self.assertIsNotNone(self.show.workflow())
        self.assertIn(self.show.workflow().id,
                      {w.id for w in W.builtin_workflows(W.SCOPE_EPISODE)})

    def test_the_shipped_ones_are_all_offered(self):
        offered = {w.id for w in self.show.workflows()}
        self.assertLessEqual(
            {w.id for w in W.builtin_workflows(W.SCOPE_EPISODE)}, offered)

    def test_choosing_one_is_remembered(self):
        self.show.use_workflow("quick")
        self.assertEqual(self.show.workflow().id, "quick")

    def test_it_survives_closing_and_reopening(self):
        self.show.use_workflow("quick")
        where = self.show.directory
        self.show.close()
        with Show.open(where) as reopened:
            self.assertEqual(reopened.workflow().id, "quick")
        self.show = Show.open(where)        # for the cleanup

    def test_choosing_one_that_does_not_exist_is_refused(self):
        with self.assertRaises(ShowError):
            self.show.use_workflow("invented")

    def test_a_workflow_of_your_own_can_be_saved(self):
        mine = W.Workflow("mine", "My way", activity_ids=("transcribe",))
        self.show.save_workflow(mine)
        self.assertIn("mine", {w.id for w in self.show.workflows()})

    def test_and_used(self):
        self.show.save_workflow(
            W.Workflow("mine", "My way", activity_ids=("transcribe",)))
        self.show.use_workflow("mine")
        self.assertEqual(self.show.workflow().activity_ids, ("transcribe",))

    def test_editing_one_is_saving_it_again(self):
        """Adding and removing steps is the whole of editing a workflow."""
        mine = W.Workflow("mine", "My way", activity_ids=("transcribe",))
        self.show.save_workflow(mine)
        self.show.save_workflow(
            mine.with_activities(("transcribe", "chapters")))
        self.show.use_workflow("mine")
        self.assertEqual(self.show.workflow().activity_ids,
                         ("transcribe", "chapters"))

    def test_duplicating_one_leaves_the_original_alone(self):
        original = self.show.workflow()
        copy = W.Workflow(f"{original.id}-copy", "A copy",
                          activity_ids=original.activity_ids[:2])
        self.show.save_workflow(copy)
        self.assertEqual(self.show.workflow().activity_ids,
                         original.activity_ids)
        self.assertIn(f"{original.id}-copy", {w.id for w in self.show.workflows()})

    def test_one_cannot_be_saved_under_a_shipped_id(self):
        """It would be stored and never read: the shipped one answers to
        that id first."""
        shipped = self.show.workflow()
        with self.assertRaises(ShowError):
            self.show.save_workflow(
                W.Workflow(shipped.id, "Mine", activity_ids=("transcribe",)))
        self.assertEqual(self.show.workflow().activity_ids,
                         shipped.activity_ids)

    def test_one_of_yours_can_be_deleted_and_the_show_still_works(self):
        self.show.save_workflow(
            W.Workflow("mine", "My way", activity_ids=("transcribe",)))
        self.show.use_workflow("mine")
        self.show.delete_workflow("mine")
        # Falls back rather than leaving the show with no way of working.
        self.assertIsNotNone(self.show.workflow())
        self.assertNotEqual(self.show.workflow().id, "mine")

    def test_a_workflow_belongs_to_one_scope(self):
        self.show.save_workflow(
            W.Workflow("showish", "Show things", scope=W.SCOPE_SHOW,
                       activity_ids=("create_episode",)))
        self.assertIn("showish", {w.id for w in self.show.workflows(W.SCOPE_SHOW)})
        self.assertNotIn("showish", {w.id for w in self.show.workflows()})

    def test_two_shows_can_work_differently(self):
        other = Show.create(os.path.join(self.tmp, "Other"), "Other")
        self.addCleanup(other.close)
        self.show.use_workflow("quick")
        self.assertNotEqual(self.show.workflow().id, other.workflow().id)
