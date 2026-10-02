"""Tests for :mod:`podlibre.workflow` — activities, workflows, derived progress.

    python -m unittest discover -s tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import fields as F          # noqa: E402
from podlibre import workflow as W        # noqa: E402
from podlibre.show import Show            # noqa: E402


class WorkflowTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-wf-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")
        self.ctx = W.Context(self.show, self.episode.id)
        self.known = W.registry()
        #: Everything the built-in activities can route to.
        self.installed = {"rss_import"}

    def states(self, workflow=W.FULL_EPISODE):
        return {a.id: s for a, s in
                W.progress(workflow, self.known, self.ctx, self.installed)}

    def add_clip(self):
        """Give the episode a track with audio on it, as an importer would."""
        with self.show._write() as db:
            track = db.execute(
                "INSERT INTO track (episode_id, name) VALUES (?, 'Camille')",
                (self.episode.id,)).lastrowid
            db.execute(
                "INSERT INTO clip (track_id, source, start_ms, duration_ms) "
                "VALUES (?, 'episodes/le-son-du-silence/camille.wav', 0, 1000)",
                (track,))

    def add_segment(self):
        with self.show._write() as db:
            db.execute(
                "INSERT INTO segment (episode_id, start_ms, end_ms, text) "
                "VALUES (?, 0, 1000, 'Bienvenue')", (self.episode.id,))


class TestActivities(unittest.TestCase):
    def test_the_shipped_set_matches_the_project_description(self):
        """Fifteen activities are drawn on page 7; these are them, plus import."""
        episode_steps = [a for a in W.BUILTIN_ACTIVITIES
                         if a.scope == W.SCOPE_EPISODE]
        self.assertEqual(len(episode_steps), 13)
        self.assertEqual(len(W.BUILTIN_ACTIVITIES), 17)

    def test_ids_are_unique(self):
        ids = [a.id for a in W.BUILTIN_ACTIVITIES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_phase_is_a_real_one(self):
        for activity in W.BUILTIN_ACTIVITIES:
            self.assertIn(activity.phase, W.PHASES + (W.OTHER_PHASE,))

    def test_an_activity_needs_an_id(self):
        with self.assertRaises(ValueError):
            W.Activity("")

    def test_an_unknown_scope_is_refused(self):
        with self.assertRaises(ValueError):
            W.Activity("x", scope="galaxy")

    def test_a_shipped_activity_is_named_through_the_catalogue(self):
        transcribe = W.builtin_registry()["transcribe"]
        self.assertEqual(transcribe.display_title(lambda k: f"<{k}>"),
                         "<activity.transcribe.title>")

    def test_a_declared_activity_brings_its_own_strings(self):
        """Podlibre's catalogue has no keys for an extension it never heard of."""
        mine = W.Activity("third_party", title="Mine", hint="What it does")
        self.assertEqual(mine.display_title(lambda k: f"<{k}>"), "Mine")
        self.assertEqual(mine.display_hint(lambda k: f"<{k}>"), "What it does")


class TestRegistry(unittest.TestCase):
    def test_a_plugin_adds_an_activity(self):
        known = W.registry([W.Activity("tag_mood", provides=("mood_tagger",))])
        self.assertIn("tag_mood", known)
        self.assertIn("transcribe", known)

    def test_a_plugin_can_replace_a_shipped_one(self):
        known = W.registry([W.Activity("transcribe", provides=("whisper_pro",))])
        self.assertEqual(known["transcribe"].provides, ("whisper_pro",))


class TestDerivedCompletion(WorkflowTestCase):
    def test_nothing_is_done_on_a_fresh_episode(self):
        states = self.states()
        self.assertEqual(states["import_audio"], W.STATE_CURRENT)
        self.assertNotIn(W.STATE_DONE, states.values())

    def test_importing_audio_shows_as_done(self):
        self.add_clip()
        self.assertEqual(self.states()["import_audio"], W.STATE_DONE)

    def test_transcribing_shows_as_done(self):
        self.add_segment()
        self.assertEqual(self.states()["transcribe"], W.STATE_DONE)

    def test_chapters_show_as_done(self):
        with self.show._write() as db:
            db.execute("INSERT INTO chapter (episode_id, start_ms, title) "
                       "VALUES (?, 0, 'Générique')", (self.episode.id,))
        self.assertEqual(self.states()["chapters"], W.STATE_DONE)

    def test_exporting_is_seen_on_disk(self):
        folder = os.path.join(self.show.directory, self.episode.directory)
        self.assertEqual(self.states()["export_local"], W.STATE_READY)
        open(os.path.join(folder, "export.mp3"), "wb").close()
        self.assertEqual(self.states()["export_local"], W.STATE_DONE)

    def test_undoing_the_work_undoes_the_tick(self):
        """The reason completion is derived rather than stored."""
        self.add_segment()
        self.assertEqual(self.states()["transcribe"], W.STATE_DONE)
        with self.show._write() as db:
            db.execute("DELETE FROM segment")
        self.assertNotEqual(self.states()["transcribe"], W.STATE_DONE)

    def test_a_broken_test_reads_as_not_done_rather_than_breaking(self):
        exploding = W.Activity("boom", complete=lambda c: 1 / 0)
        self.assertFalse(exploding.is_complete(self.ctx))


class TestMarks(WorkflowTestCase):
    def test_a_step_that_leaves_no_trace_has_no_test(self):
        self.assertIsNone(self.known["reduce_noise"].complete)

    def test_marking_it_by_hand_completes_it(self):
        self.assertEqual(self.states()["reduce_noise"], W.STATE_READY)
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise")
        self.assertEqual(self.states()["reduce_noise"], W.STATE_DONE)

    def test_a_mark_can_be_taken_back(self):
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise")
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise", done=False)
        self.assertEqual(self.states()["reduce_noise"], W.STATE_READY)

    def test_marks_travel_with_the_show(self):
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise")
        self.show.close()
        reopened = Show.open(os.path.join(self.tmp, "Ondes Courtes"))
        self.addCleanup(reopened.close)
        ctx = W.Context(reopened, self.episode.id)
        self.assertIn("reduce_noise", ctx.marks(W.SCOPE_EPISODE))

    def test_a_mark_belongs_to_one_episode(self):
        other = self.show.add_episode("Micros de poche")
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise")
        self.assertEqual(W.Context(self.show, other.id).marks(W.SCOPE_EPISODE),
                         set())


class TestProgress(WorkflowTestCase):
    def test_exactly_one_step_is_current(self):
        states = list(self.states().values())
        self.assertEqual(states.count(W.STATE_CURRENT), 1)

    def test_the_current_step_moves_as_work_is_done(self):
        self.assertEqual(self.states()["import_audio"], W.STATE_CURRENT)
        self.add_clip()
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise")
        self.ctx.mark(W.SCOPE_EPISODE, "compress_audio")
        self.ctx.mark(W.SCOPE_EPISODE, "normalise_audio")
        self.assertEqual(self.states()["transcribe"], W.STATE_CURRENT)

    def test_a_step_with_no_plugin_is_shown_not_hidden(self):
        """Hiding what you cannot do stops the workflow being a map."""
        known = W.registry([W.Activity("publish_host", provides=("castopod",))])
        rows = dict((a.id, s) for a, s in
                    W.progress(W.FULL_EPISODE, known, self.ctx, installed=()))
        self.assertEqual(rows["publish_host"], W.STATE_NEEDS_PLUGIN)

    def test_an_unservable_step_is_never_the_current_one(self):
        known = W.registry([W.Activity("import_audio", provides=("missing",))])
        rows = dict((a.id, s) for a, s in
                    W.progress(W.FULL_EPISODE, known, self.ctx, installed=()))
        self.assertEqual(rows["import_audio"], W.STATE_NEEDS_PLUGIN)
        self.assertEqual(rows["reduce_noise"], W.STATE_CURRENT)

    def test_completion_ignores_what_cannot_be_served(self):
        known = W.registry([W.Activity("publish_host", provides=("castopod",))])
        done, total = W.completion(W.FULL_EPISODE, known, self.ctx, installed=())
        self.assertEqual(done, 0)
        self.assertEqual(total, len(W.FULL_EPISODE.activity_ids) - 1)

    def test_a_workflow_keeps_an_id_whose_plugin_left(self):
        """Reinstalling must put the step back where it was."""
        mine = W.FULL_EPISODE.with_activities(
            W.FULL_EPISODE.activity_ids + ("tag_mood",))
        self.assertIn("tag_mood", mine.activity_ids)
        self.assertNotIn("tag_mood", [a.id for a in mine.resolve(self.known)])


class TestPhases(WorkflowTestCase):
    def test_phases_come_in_the_declared_order(self):
        phases = [p for p, _, _ in
                  W.phase_progress(W.FULL_EPISODE, self.known, self.ctx,
                                   self.installed)]
        self.assertEqual(phases, ["prepare", "transcribe", "edit", "enrich",
                                  "publish"])

    def test_only_the_phases_in_use_are_returned(self):
        phases = [p for p, _, _ in
                  W.phase_progress(W.QUICK_EPISODE, self.known, self.ctx,
                                   self.installed)]
        self.assertNotIn("show", phases)

    def test_a_phase_holding_the_current_step_is_current(self):
        rows = dict((p, s) for p, s, _ in
                    W.phase_progress(W.FULL_EPISODE, self.known, self.ctx,
                                     self.installed))
        self.assertEqual(rows["prepare"], W.STATE_CURRENT)

    def test_a_phase_is_done_when_all_of_it_is(self):
        self.add_clip()
        for step in ("reduce_noise", "compress_audio", "normalise_audio"):
            self.ctx.mark(W.SCOPE_EPISODE, step)
        rows = dict((p, s) for p, s, _ in
                    W.phase_progress(W.FULL_EPISODE, self.known, self.ctx,
                                     self.installed))
        self.assertEqual(rows["prepare"], W.STATE_DONE)

    def test_an_unphased_activity_lands_at_the_end(self):
        known = W.registry([W.Activity("tag_mood")])
        mine = W.FULL_EPISODE.with_activities(
            ("import_audio", "tag_mood", "transcribe"))
        phases = [p for p, _, _ in
                  W.phase_progress(mine, known, self.ctx, self.installed)]
        self.assertEqual(phases[-1], W.OTHER_PHASE)


class TestWorkflows(unittest.TestCase):
    def test_the_full_workflow_follows_the_project_description(self):
        self.assertEqual(W.FULL_EPISODE.activity_ids[0], "import_audio")
        self.assertEqual(W.FULL_EPISODE.activity_ids[-1], "publish_host")

    def test_every_shipped_id_resolves(self):
        known = W.builtin_registry()
        for flow in W.BUILTIN_WORKFLOWS:
            self.assertEqual(len(flow.resolve(known)), len(flow.activity_ids),
                             f"{flow.id} names an activity nothing defines")

    def test_each_scope_has_a_workflow(self):
        for scope in W.SCOPES:
            self.assertTrue(W.builtin_workflows(scope), scope)

    def test_a_workflow_is_data_and_can_be_rewritten(self):
        mine = W.QUICK_EPISODE.with_activities(("transcribe", "export_local"))
        self.assertEqual(mine.activity_ids, ("transcribe", "export_local"))
        self.assertEqual(W.QUICK_EPISODE.activity_ids[0], "import_audio",
                         "the shipped workflow must not have been mutated")


if __name__ == "__main__":
    unittest.main()


class TestAskingTheDataAgain(WorkflowTestCase):
    """A context may outlive the data; it must not report a stale answer.

    One traversal asks the same questions a dozen times, so the answers are
    cached for the length of one. Holding them longer would mean an episode that
    had been edited still showing the work as done.
    """

    def test_a_reused_context_notices_work_appearing(self):
        self.assertEqual(self.states()["transcribe"], W.STATE_READY)
        self.add_segment()
        self.assertEqual(self.states()["transcribe"], W.STATE_DONE)

    def test_a_reused_context_notices_work_disappearing(self):
        self.add_segment()
        self.assertEqual(self.states()["transcribe"], W.STATE_DONE)
        with self.show._write() as db:
            db.execute("DELETE FROM segment")
        self.assertNotEqual(self.states()["transcribe"], W.STATE_DONE)

    def test_a_reused_context_notices_a_mark_being_taken_back(self):
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise")
        self.assertEqual(self.states()["reduce_noise"], W.STATE_DONE)
        self.ctx.mark(W.SCOPE_EPISODE, "reduce_noise", done=False)
        self.assertEqual(self.states()["reduce_noise"], W.STATE_READY)
