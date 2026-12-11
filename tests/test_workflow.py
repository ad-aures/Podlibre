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

#: A workflow somebody made, with every episode activity in it: the ones a
#: bundled plugin serves and the ones nothing does.
EVERY_STEP = W.Workflow(
    "every", "Every step",
    activity_ids=tuple(activity.id for activity in W.BUILTIN_ACTIVITIES
                       if activity.scope == W.SCOPE_EPISODE))


class WorkflowTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-wf-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")
        self.ctx = W.Context(self.show, self.episode.id)
        #: A plugin serving every episode step, so these tests are about
        #: completion and marks rather than about availability. A shipped step
        #: that nothing provides now reads as needs_plugin, correctly, and a
        #: test of derived completion should not have to care.
        self.installed = {"local_audio", "everything"}
        self.known = W.registry([
            W.Activity(activity.id, activity.scope, activity.phase,
                       provides=("everything",), complete=activity.complete,
                       icon=activity.icon)
            for activity in W.BUILTIN_ACTIVITIES if not activity.shell])

    def states(self, workflow=EVERY_STEP):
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
        """The diagram on page 7 draws fifteen activities as an episode's
        work. Eight of them are: exporting and publishing both turn out to
        belong to the podcast -- and to be the same step, since one feed
        covers every episode and the files it points at are what exporting
        writes -- and the four filters turn out to be one step, because they
        are one decision applied in one pass. The rest is what Podlibre puts
        around them -- making a show, opening one that already exists,
        importing one, describing it, listing its episodes."""
        episode_steps = [a for a in W.BUILTIN_ACTIVITIES
                         if a.scope == W.SCOPE_EPISODE]
        self.assertEqual(len(episode_steps), 8)
        self.assertEqual(len(W.BUILTIN_ACTIVITIES), 16)
        added = {a.id for a in W.BUILTIN_ACTIVITIES
                 if a.scope != W.SCOPE_EPISODE}
        self.assertEqual(added, {"create_show", "add_show", "import_show",
                                 "create_episode", "episodes",
                                 "show_metadata",
                                 "publish_show", "publish_host"})

    def test_publishing_is_the_podcasts_work_and_nothing_elses(self):
        """One feed covers every episode, so there is nothing an episode on
        its own can publish. It had a Publish phase whose only possible
        outcome was a file sitting on this machine."""
        publishing = [a for a in W.BUILTIN_ACTIVITIES if a.phase == "publish"]
        self.assertEqual({a.id for a in publishing},
                         {"publish_show", "publish_host"})
        for activity in publishing:
            self.assertEqual(activity.scope, W.SCOPE_SHOW, activity.id)

    def test_exporting_is_part_of_publishing_rather_than_a_step_of_its_own(self):
        """Laying the episodes out wrote files that nothing but publishing
        reads, and publishing refused to run until it had them: one action
        drawn as two rows, where doing only the first left a folder of audio
        and a podcast that was still not published. `export` stays in the
        vocabulary of phases for a plugin that means something else by it."""
        self.assertEqual([a.id for a in W.BUILTIN_ACTIVITIES
                          if a.phase == "export"], [])
        self.assertIn("export", W.PHASES)

    def test_an_episodes_own_work_ends_with_its_metadata(self):
        episode_steps = [a.id for a in W.BUILTIN_ACTIVITIES
                         if a.scope == W.SCOPE_EPISODE]
        self.assertNotIn("export_local", episode_steps)
        self.assertEqual(W.FULL_EPISODE.activity_ids[-1], "metadata")
        self.assertEqual(W.QUICK_EPISODE.activity_ids[-1], "metadata")

    def test_a_plugin_serving_a_shipped_step_is_drawn_like_it(self):
        """The glyph belongs to the step rather than to whoever serves it.
        The four bundled filters named none and were drawn with a blank where
        every step around them had its icon."""
        known = W.registry(
            [W.Activity("filter_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("filters",))])
        self.assertEqual(known["filter_audio"].icon,
                         W.builtin_registry()["filter_audio"].icon)
        # Everything else about it is still the plugin's.
        self.assertEqual(known["filter_audio"].provides, ("filters",))

    def test_but_a_plugin_may_name_its_own(self):
        known = W.registry(
            [W.Activity("filter_audio", W.SCOPE_EPISODE, "prepare",
                        provides=("filters",), icon="wave")])
        self.assertEqual(known["filter_audio"].icon, "wave")

    def test_a_step_a_plugin_invented_keeps_having_no_icon(self):
        """Nothing shipped to borrow one from, and a wrong glyph is worse
        than none."""
        known = W.registry([W.Activity("tag_mood", W.SCOPE_EPISODE)])
        self.assertIsNone(known["tag_mood"].icon)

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
        self.assertEqual(states["import_audio"], W.STATE_READY)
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

    def test_an_export_is_seen_on_disk(self):
        """What a plugin exporting one episode at a time would read. No
        shipped step asks any more -- exporting is the podcast's work -- but
        the question is still the folder's to answer rather than a flag's."""
        folder = os.path.join(self.show.directory, self.episode.directory)
        self.assertFalse(self.ctx.has_export)
        open(os.path.join(folder, "export.mp3"), "wb").close()
        self.assertTrue(self.ctx.has_export)

    def test_undoing_the_work_undoes_the_tick(self):
        """The reason completion is derived rather than stored."""
        self.add_segment()
        self.assertEqual(self.states()["transcribe"], W.STATE_DONE)
        with self.show._write() as db:
            db.execute("DELETE FROM segment")
        self.assertNotEqual(self.states()["transcribe"], W.STATE_DONE)

    def test_a_step_is_done_when_what_it_produces_is_there(self):
        """What a plugin's step is told by every page that describes one:
        a step naming what it leaves behind needs no test of its own."""
        self.show.register_fields([
            F.FieldDef(key="mood", target=F.EPISODE, owner="tagger"),
            F.FieldDef(key="tempo", target=F.EPISODE, owner="tagger")])
        tagging = W.Activity("tag_mood", produces=("mood", "tempo"))
        self.assertFalse(tagging.is_complete(self.ctx))
        self.show.set_field(F.EPISODE, self.episode.id, "mood", "calm")
        self.ctx.invalidate()
        self.assertFalse(tagging.is_complete(self.ctx), "one of two")
        self.show.set_field(F.EPISODE, self.episode.id, "tempo", "slow")
        self.ctx.invalidate()
        self.assertTrue(tagging.is_complete(self.ctx))

    def test_but_its_own_test_has_the_last_word(self):
        self.show.register_fields([
            F.FieldDef(key="mood", target=F.EPISODE, owner="tagger")])
        self.show.set_field(F.EPISODE, self.episode.id, "mood", "calm")
        tagging = W.Activity("tag_mood", produces=("mood",),
                             complete=lambda context: False)
        self.assertFalse(tagging.is_complete(self.ctx))

    def test_a_broken_test_reads_as_not_done_rather_than_breaking(self):
        exploding = W.Activity("boom", complete=lambda c: 1 / 0)
        self.assertFalse(exploding.is_complete(self.ctx))


class TestMarks(WorkflowTestCase):
    def test_a_step_that_leaves_no_trace_has_no_test(self):
        self.assertIsNone(self.known["filter_audio"].complete)

    def test_marking_it_by_hand_completes_it(self):
        self.assertEqual(self.states()["filter_audio"], W.STATE_READY)
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio")
        self.assertEqual(self.states()["filter_audio"], W.STATE_DONE)

    def test_a_mark_can_be_taken_back(self):
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio")
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio", done=False)
        self.assertEqual(self.states()["filter_audio"], W.STATE_READY)

    def test_marks_travel_with_the_show(self):
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio")
        self.show.close()
        reopened = Show.open(os.path.join(self.tmp, "Ondes Courtes"))
        self.addCleanup(reopened.close)
        ctx = W.Context(reopened, self.episode.id)
        self.assertIn("filter_audio", ctx.marks(W.SCOPE_EPISODE))

    def test_a_mark_belongs_to_one_episode(self):
        other = self.show.add_episode("Micros de poche")
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio")
        self.assertEqual(W.Context(self.show, other.id).marks(W.SCOPE_EPISODE),
                         set())


class TestProgress(WorkflowTestCase):
    def test_every_step_is_judged_on_its_own(self):
        """There is no single place you are.

        Work on a podcast is not a queue: several steps can be under way, and
        several can be waiting on different things. A state that singles out
        one step as *the* one hides that.
        """
        states = self.states()
        self.assertEqual(set(states.values()) - set(W.STATES), set())
        self.assertGreater(list(states.values()).count(W.STATE_READY), 1)

    def test_doing_work_changes_only_that_step(self):
        before = self.states()
        self.add_clip()
        after = self.states()
        changed = [key for key in before if before[key] != after[key]]
        self.assertEqual(changed, ["import_audio"])
        self.assertEqual(after["import_audio"], W.STATE_DONE)

    def test_a_step_with_no_plugin_is_drawn_as_needing_one(self):
        """Drawn, not hidden: the workflow is a map of making a podcast, and
        a map with its unreachable parts rubbed out stops being one. The row
        says what is in the way and leads to the screen that can fix it."""
        known = dict(self.known)
        known["chapters"] = W.Activity("chapters",
                                       provides=("not_installed",))
        rows = dict((a.id, s) for a, s in
                    W.progress(EVERY_STEP, known, self.ctx, self.installed))
        self.assertEqual(rows["chapters"], W.STATE_NEEDS_PLUGIN)
        self.assertIn("metadata", rows)

    def test_with_nothing_installed_every_step_is_still_drawn(self):
        """Every shipped activity used to claim to be servable, so the
        workflow drew thirteen steps as ready and then refused to open any
        of them. Now they are all drawn and the ones nobody provides say so,
        which is the whole map with the gaps marked."""
        known = W.registry()
        rows = dict((a.id, s) for a, s in
                    W.progress(EVERY_STEP, known, self.ctx, installed=()))
        self.assertEqual(len(rows), len(EVERY_STEP.activity_ids))
        unservable = {a.id for a in known.values() if not a.shell}
        for step, state in rows.items():
            if step in unservable:
                self.assertEqual(state, W.STATE_NEEDS_PLUGIN, step)
            else:
                self.assertNotEqual(state, W.STATE_NEEDS_PLUGIN, step)

    def test_and_the_ones_it_serves_itself_are_offered(self):
        """`metadata` is one: Podlibre edits an episode's fields itself."""
        known = W.registry()
        rows = dict((a.id, s) for a, s in
                    W.progress(EVERY_STEP, known, self.ctx, installed=()))
        self.assertIn("metadata", rows)

    def test_what_the_application_itself_does_never_needs_a_plugin(self):
        """Describing a podcast and listing its episodes are Podlibre's own
        work. Publishing is not: it is in the podcast's workflow because
        publishing is part of making one, so with nothing to serve it the
        row is drawn asking for a plugin."""
        rows = dict((a.id, s) for a, s in
                    W.progress(W.SHOW_WORKFLOW, W.registry(), self.ctx,
                               installed=()))
        self.assertNotEqual(rows["show_metadata"], W.STATE_NEEDS_PLUGIN)
        self.assertNotEqual(rows["episodes"], W.STATE_NEEDS_PLUGIN)
        self.assertEqual(rows["publish_show"], W.STATE_NEEDS_PLUGIN)

    def test_an_unservable_step_does_not_hold_up_the_others(self):
        known = dict(self.known)
        known["import_audio"] = W.Activity("import_audio",
                                           provides=("not_installed",))
        rows = dict((a.id, s) for a, s in
                    W.progress(EVERY_STEP, known, self.ctx, self.installed))
        self.assertEqual(rows["import_audio"], W.STATE_NEEDS_PLUGIN)
        self.assertEqual(rows["filter_audio"], W.STATE_READY)

    def test_completion_ignores_what_cannot_be_served(self):
        """Counting a step nobody can do against you is discouraging and wrong."""
        known = dict(self.known)
        known["chapters"] = W.Activity("chapters",
                                       provides=("not_installed",))
        done, total = W.completion(EVERY_STEP, known, self.ctx,
                                   self.installed)
        self.assertEqual(done, 0)
        self.assertEqual(total, len(EVERY_STEP.activity_ids) - 1)

    def test_a_workflow_keeps_an_id_whose_plugin_left(self):
        """Reinstalling must put the step back where it was."""
        mine = EVERY_STEP.with_activities(
            EVERY_STEP.activity_ids + ("tag_mood",))
        self.assertIn("tag_mood", mine.activity_ids)
        self.assertNotIn("tag_mood", [a.id for a in mine.resolve(self.known)])


class TestWhichWorkflowsAreWorkable(unittest.TestCase):
    """A workflow every step of which needs a plugin nobody has installed
    draws as an empty strip and cannot be worked through, so it is not
    offered: not in the strip's menu, not in the editor's list."""

    def setUp(self):
        self.known = W.registry([
            W.Activity("tag_mood", provides=("tagger",)),
            W.Activity("invent_music", provides=("composer",))])
        self.mine = W.Workflow("mine", "Mine",
                               activity_ids=("tag_mood", "invent_music"))
        self.nobodys = W.Workflow("nobodys", "Nobody's",
                                  activity_ids=("invent_music",))

    def workable(self, installed):
        return [one.id for one in
                W.workable([self.mine, self.nobodys], self.known, installed)]

    def test_one_step_something_serves_is_enough(self):
        """The rest of it is drawn when the rest is installed."""
        self.assertEqual(self.workable({"tagger"}), ["mine"])

    def test_a_workflow_nothing_can_serve_is_not_offered(self):
        self.assertEqual(self.workable(set()), [])

    def test_and_both_when_both_can_be_served(self):
        self.assertEqual(self.workable({"tagger", "composer"}),
                         ["mine", "nobodys"])

    def test_the_shipped_ones_are_workable_with_nothing_installed(self):
        """Podlibre serves steps of each of them itself: describing a podcast,
        its episodes, an episode's metadata, making a podcast and opening
        one. A fresh install with no plugins at all still has workflows."""
        offered = [one.id for one in
                   W.workable(W.BUILTIN_WORKFLOWS, W.registry(), set())]
        self.assertEqual(offered, [one.id for one in W.BUILTIN_WORKFLOWS])


class TestPhases(WorkflowTestCase):
    def test_phases_come_in_the_declared_order(self):
        phases = [p for p, _, _ in
                  W.phase_progress(EVERY_STEP, self.known, self.ctx,
                                   self.installed)]
        # Neither `export` nor `publish`: an episode's own work ends with its
        # metadata, and laying the files out and pointing a feed at them are
        # both the podcast's.
        self.assertEqual(phases, ["prepare", "transcribe", "edit", "enrich"])

    def test_the_podcasts_steps_are_a_phase_each(self):
        """The strip draws one chip per phase. With `episodes` sharing the
        `show` phase, three steps drew two chips and the episode list was
        not reachable from the strip at all."""
        phases = [p for p, _, _ in
                  W.phase_progress(W.SHOW_WORKFLOW, self.known, self.ctx,
                                   self.installed)]
        self.assertEqual(phases, ["show", "episodes", "publish"])

    def test_only_the_phases_in_use_are_returned(self):
        phases = [p for p, _, _ in
                  W.phase_progress(W.QUICK_EPISODE, self.known, self.ctx,
                                   self.installed)]
        self.assertNotIn("show", phases)

    def test_a_phase_with_something_startable_is_ready(self):
        rows = dict((p, s) for p, s, _ in
                    W.phase_progress(EVERY_STEP, self.known, self.ctx,
                                     self.installed))
        self.assertEqual(rows["prepare"], W.STATE_READY)

    def test_a_phase_is_done_when_all_of_it_is(self):
        self.add_clip()
        for step in ("import_audio", "filter_audio"):
            self.ctx.mark(W.SCOPE_EPISODE, step)
        rows = dict((p, s) for p, s, _ in
                    W.phase_progress(EVERY_STEP, self.known, self.ctx,
                                     self.installed))
        self.assertEqual(rows["prepare"], W.STATE_DONE)

    def test_an_unphased_activity_lands_at_the_end(self):
        # Served, like the rest of this fixture: an unserved step draws
        # as `needs_plugin`, and this test is about the order of phases.
        known = W.registry([W.Activity("tag_mood",
                                       provides=("everything",))])
        mine = EVERY_STEP.with_activities(
            ("import_audio", "tag_mood", "transcribe"))
        phases = [p for p, _, _ in
                  W.phase_progress(mine, known, self.ctx, self.installed)]
        self.assertEqual(phases[-1], W.OTHER_PHASE)


class TestWorkflows(unittest.TestCase):
    def test_the_full_workflow_starts_with_the_recording(self):
        self.assertEqual(W.FULL_EPISODE.activity_ids[0], "import_audio")

    def test_every_shipped_id_resolves(self):
        known = W.builtin_registry()
        for flow in W.BUILTIN_WORKFLOWS:
            self.assertEqual(len(flow.resolve(known)), len(flow.activity_ids),
                             f"{flow.id} names an activity nothing defines")

    def test_each_scope_has_a_workflow(self):
        for scope in W.SCOPES:
            self.assertTrue(W.builtin_workflows(scope), scope)

    def test_a_workflow_is_data_and_can_be_rewritten(self):
        mine = W.QUICK_EPISODE.with_activities(("transcribe", "metadata"))
        self.assertEqual(mine.activity_ids, ("transcribe", "metadata"))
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
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio")
        self.assertEqual(self.states()["filter_audio"], W.STATE_DONE)
        self.ctx.mark(W.SCOPE_EPISODE, "filter_audio", done=False)
        self.assertEqual(self.states()["filter_audio"], W.STATE_READY)


class TestWaitingOnSomething(WorkflowTestCase):
    """A step that needs data it has not got is waiting, not ready.

    Before this, every step a plugin could serve read as ready, and the only
    way to find out it was not was to open it and be told. Saying which field
    is missing turns "you cannot do this yet" into something the application
    works out rather than something the user guesses.
    """

    def workflow_with(self, activity):
        known = W.registry([activity])
        mine = W.Workflow("test", "Test", activity_ids=(activity.id,))
        return dict((a.id, s) for a, s in
                    W.progress(mine, known, self.ctx, installed=("mine",)))

    def test_a_step_whose_input_is_missing_is_waiting(self):
        rows = self.workflow_with(W.Activity(
            "needs_a_summary", provides=("mine",), requires=("summary",)))
        self.assertEqual(rows["needs_a_summary"], W.STATE_NOT_READY)

    def test_it_becomes_ready_once_the_input_exists(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "A room.")
        rows = self.workflow_with(W.Activity(
            "needs_a_summary", provides=("mine",), requires=("summary",)))
        self.assertEqual(rows["needs_a_summary"], W.STATE_READY)

    def test_it_says_which_field_is_missing(self):
        """"Not ready" with no reason is a slower way of saying no."""
        activity = W.Activity("two_inputs", provides=("mine",),
                              requires=("summary", "season"))
        self.show.set_field(F.EPISODE, self.episode.id, "season", 2)
        self.assertEqual(activity.missing(self.ctx), ("summary",))

    def test_a_step_requiring_nothing_is_never_waiting(self):
        rows = self.workflow_with(W.Activity("free", provides=("mine",)))
        self.assertEqual(rows["free"], W.STATE_READY)

    def test_an_empty_value_does_not_count_as_present(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "")
        rows = self.workflow_with(W.Activity(
            "needs_a_summary", provides=("mine",), requires=("summary",)))
        self.assertEqual(rows["needs_a_summary"], W.STATE_NOT_READY)

    def test_done_still_beats_waiting(self):
        """A step already finished is finished, whatever its inputs say."""
        activity = W.Activity("already", provides=("mine",),
                              requires=("summary",))
        self.ctx.mark(W.SCOPE_EPISODE, "already")
        self.assertEqual(self.workflow_with(activity)["already"], W.STATE_DONE)


class TestSomethingIsRunning(WorkflowTestCase):
    """A step with a task running for it is ongoing.

    Asked of the task registry rather than stored, so a crash cannot leave the
    state behind: a task that is gone is not running.
    """

    def running(self, *owners):
        return W.Context(self.show, self.episode.id, running=lambda: set(owners))

    def states_with(self, context, activity):
        known = W.registry([activity])
        mine = W.Workflow("test", "Test", activity_ids=(activity.id,))
        return dict((a.id, s) for a, s in
                    W.progress(mine, known, context, installed=("mine",)))

    def test_a_running_task_makes_its_step_ongoing(self):
        activity = W.Activity("works", provides=("mine",))
        rows = self.states_with(self.running("mine"), activity)
        self.assertEqual(rows["works"], W.STATE_ONGOING)

    def test_a_task_for_another_plugin_does_not(self):
        activity = W.Activity("works", provides=("mine",))
        rows = self.states_with(self.running("somebody_else"), activity)
        self.assertEqual(rows["works"], W.STATE_READY)

    def test_nothing_running_is_not_ongoing(self):
        activity = W.Activity("works", provides=("mine",))
        rows = self.states_with(self.running(), activity)
        self.assertEqual(rows["works"], W.STATE_READY)

    def test_done_beats_ongoing(self):
        """Finished work does not become unfinished because a task lingers."""
        activity = W.Activity("works", provides=("mine",))
        context = self.running("mine")
        context.mark(W.SCOPE_EPISODE, "works")
        self.assertEqual(self.states_with(context, activity)["works"],
                         W.STATE_DONE)

    def test_a_registry_that_cannot_be_read_does_not_stop_the_drawing(self):
        def angry():
            raise RuntimeError("gone")

        context = W.Context(self.show, self.episode.id, running=angry)
        activity = W.Activity("works", provides=("mine",))
        self.assertEqual(self.states_with(context, activity)["works"],
                         W.STATE_READY)


class TestTheStepYouAreOn(WorkflowTestCase):
    """`active` is the one state a traversal cannot work out.

    The show file says what is finished and what is running. Only the window
    knows what somebody has open in front of them, so it hands that in.
    """

    def states(self, active: str = "", workflow=EVERY_STEP):
        return {a.id: s for a, s in
                W.progress(workflow, self.known, self.ctx, self.installed,
                           active)}

    def test_the_one_that_is_open_and_unfinished_is_active(self):
        self.assertEqual(self.states("import_audio")["import_audio"],
                         W.STATE_ACTIVE)

    def test_and_it_is_the_only_row_that_changes(self):
        was, now = self.states(), self.states("import_audio")
        self.assertEqual(
            {step: state for step, state in now.items() if step != "import_audio"},
            {step: state for step, state in was.items() if step != "import_audio"})

    def test_nothing_is_active_when_nobody_is_on_anything(self):
        self.assertNotIn(W.STATE_ACTIVE, self.states().values())

    def test_a_finished_step_stays_done_however_long_you_look_at_it(self):
        self.add_clip()
        self.assertEqual(self.states("import_audio")["import_audio"],
                         W.STATE_DONE)

    def test_a_running_step_stays_ongoing(self):
        """Watching a task is not the same as doing the work yourself."""
        context = W.Context(self.show, self.episode.id,
                            running=lambda: {"everything"})
        states = {a.id: s for a, s in
                  W.progress(EVERY_STEP, self.known, context,
                             self.installed, "import_audio")}
        self.assertEqual(states["import_audio"], W.STATE_ONGOING)

    def test_a_step_that_runs_itself_is_never_active(self):
        """`ready` is what sets an automatic step going, so marking the one
        on screen would stop it starting."""
        activity = W.Activity("auto", W.SCOPE_EPISODE, "prepare",
                              provides=("mine",), automatic=True)
        mine = W.Workflow("test", "Test", activity_ids=("auto",))
        rows = W.progress(mine, W.registry([activity]), self.ctx,
                          installed=("mine",), active="auto")
        self.assertEqual([state for _activity, state in rows],
                         [W.STATE_READY])
        self.assertEqual([a.id for a in W.waiting_to_start(rows)], ["auto"])

    def test_the_phase_holding_it_says_so_too(self):
        rows = W.phase_progress(EVERY_STEP, self.known, self.ctx,
                                self.installed, "import_audio")
        states = {phase: state for phase, state, _entries in rows}
        self.assertEqual(states["prepare"], W.STATE_ACTIVE)

    def test_but_a_phase_with_something_running_in_it_says_that_first(self):
        """One of them is the machine working, which outranks the human."""
        context = W.Context(self.show, self.episode.id,
                            running=lambda: {"everything"})
        rows = W.phase_progress(EVERY_STEP, self.known, context,
                                self.installed, "import_audio")
        states = {phase: state for phase, state, _entries in rows}
        self.assertEqual(states["prepare"], W.STATE_ONGOING)


class TestStartingByItself(WorkflowTestCase):
    """An automatic step runs when what it needs appears.

    The engine only says which ones are waiting to start; it starts nothing,
    because it has no idea what a process is.
    """

    def waiting(self, context, *activities):
        known = W.registry(list(activities))
        mine = W.Workflow("test", "Test",
                          activity_ids=tuple(a.id for a in activities))
        rows = W.progress(mine, known, context, installed=("mine",))
        return [a.id for a in W.waiting_to_start(rows)]

    def test_it_waits_while_its_input_is_missing(self):
        activity = W.Activity("auto", provides=("mine",), automatic=True,
                              requires=("summary",))
        self.assertEqual(self.waiting(self.ctx, activity), [])

    def test_it_is_offered_once_the_input_arrives(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "A room.")
        activity = W.Activity("auto", provides=("mine",), automatic=True,
                              requires=("summary",))
        self.assertEqual(self.waiting(self.ctx, activity), ["auto"])

    def test_it_is_not_offered_twice_while_it_runs(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "A room.")
        context = W.Context(self.show, self.episode.id,
                            running=lambda: {"mine"})
        activity = W.Activity("auto", provides=("mine",), automatic=True,
                              requires=("summary",))
        self.assertEqual(self.waiting(context, activity), [])

    def test_a_finished_one_is_not_offered_again(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "A room.")
        self.ctx.mark(W.SCOPE_EPISODE, "auto")
        activity = W.Activity("auto", provides=("mine",), automatic=True,
                              requires=("summary",))
        self.assertEqual(self.waiting(self.ctx, activity), [])

    def test_a_step_nobody_asked_to_be_automatic_is_never_offered(self):
        self.show.set_field(F.EPISODE, self.episode.id, "summary", "A room.")
        activity = W.Activity("manual", provides=("mine",),
                              requires=("summary",))
        self.assertEqual(self.waiting(self.ctx, activity), [])
