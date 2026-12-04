"""Publishing a podcast to a folder, the way Podlibre does it.

The feed itself is tested in test_feed_writing.py and the arithmetic of the
mixdown is tested here against known lengths. What this file is for is the
part that touches Podlibre: that the step reaches the workflow, that the
mixdown lands where `has_export` looks for it, and that publishing writes a
folder somebody could upload as it stands.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from xml.etree import ElementTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_ALL = all(importlib.util.find_spec(name) is not None
               for name in ("pluggy", "numpy", "pedalboard"))

from PySide6.QtWidgets import QApplication                  # noqa: E402

if HAVE_ALL:
    import numpy as np
    from podlibre import fields as F
    from podlibre import i18n, loader
    from podlibre import workflow as W
    from podlibre.show import Show
    from podlibre.tasks import TaskRegistry
    from local_publish import feed

PLUGINS = os.path.join(ROOT, "plugins")
RATE = 44100


class Shell:
    def __init__(self, show, tasks):
        self.current_show = show
        self.tasks = tasks
        self.said = []
        self.events = []
        self.language = "en"

    def set_status(self, message):
        self.said.append(message)

    def emit_event(self, name, data=None):
        self.events.append((name, data or {}))
        return data or {}


@unittest.skipUnless(HAVE_ALL, "pluggy, numpy or pedalboard is not installed")
class PublishTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-publish-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out = os.path.join(self.tmp, "upload")
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"),
                                "Ondes Courtes")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Le son du silence")

        self.shell = Shell(self.show, TaskRegistry())
        self.manager = loader.manager()
        failures = []
        loaded = loader.load_all(self.manager, [PLUGINS], context=self.shell,
                                 report=failures.append)
        self.assertEqual(failures, [])
        self.plugin, = loaded["local_publish"]
        for declared in self.manager.hook.podlibre_fields():
            self.show.register_fields(
                [d for d in declared
                 if self.show.catalogue.get(d.target, d.key) is None])
        self.plugin.episode_id = self.episode.id
        self.show.set_fields(F.SHOW, 1, {
            "description": "Short waves, long talks.",
            "author": "Benjamin", "language": "fr"})

    def a_clip(self, seconds=2, name="take.wav", episode=None):
        """Real audio on an episode, the way the importer leaves it."""
        from pedalboard.io import AudioFile

        episode = episode or self.episode
        relative = os.path.join(episode.directory, name)
        path = os.path.join(self.show.directory, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        t = np.arange(int(seconds * RATE)) / RATE
        with AudioFile(path, "w", samplerate=RATE, num_channels=1) as handle:
            handle.write((0.2 * np.sin(2 * np.pi * 220 * t))
                         .astype(np.float32).reshape(1, -1))
        self.show.add_clip(episode.id, relative, seconds * 1000,
                           start_ms=self.at_the_end(episode.id))
        self.show.set_field(F.EPISODE, episode.id, "audio_file", relative)
        return path

    def a_clip_over(self, path: str, seconds=3) -> None:
        """Rewrite a recording in place, as an audio filter does: the show
        file says exactly what it said before."""
        from pedalboard.io import AudioFile

        t = np.arange(int(seconds * RATE)) / RATE
        with AudioFile(path, "w", samplerate=RATE, num_channels=1) as handle:
            handle.write((0.2 * np.sin(2 * np.pi * 330 * t))
                         .astype(np.float32).reshape(1, -1))

    def at_the_end(self, episode_id=None) -> int:
        return max((c.start_ms + c.duration_ms for c in
                    self.show.clips(episode_id or self.episode.id)),
                   default=0)

    def run_step(self, step):
        self.plugin.start(step)
        deadline = time.time() + 120
        while time.time() < deadline:
            if not any(t.name.startswith("local_publish:")
                       for t in threading.enumerate()):
                break
            time.sleep(0.01)
        else:
            self.fail("the worker thread did not finish")
        self.app.processEvents()

    def export_name(self) -> str:
        return os.path.join(self.show.directory, self.episode.directory,
                            "export.mp3")

    def channel(self, folder=None):
        """The published feed, parsed. Read as XML by something that knows
        nothing about podcasts, which is what a feed reader is."""
        where = os.path.join(folder or self.out, "feed.xml")
        with open(where, encoding="utf-8") as handle:
            root = ElementTree.fromstring(handle.read())
        return root.find("channel")


class TestWatchingItWork(PublishTestCase):
    """A step that takes half a minute has to say how far along it is.

    Counting episodes meant a podcast with one episode showed 0% for the
    whole export and then 100%, which is a bar that answers nothing -- so
    the work is counted in milliseconds of audio, read and written.
    """

    def progress(self):
        """Every progress reading the task made, in order."""
        seen = []
        tasks = self.shell.tasks
        tasks.listen(lambda task: seen.append((task.done, task.total)))
        return seen

    def test_the_percentage_moves_inside_one_episode(self):
        """Longer than one block of audio, which is what it takes to show
        the bar moving at all: a block is a few seconds."""
        self.a_clip(seconds=15)
        seen = self.progress()
        self.run_step("publish_show")
        # The export's own readings: the publishing half that follows counts
        # files, and two counts in one list is not a percentage.
        percents = sorted({round(done / total * 100) for done, total in seen
                           if total and total > 10 and done})
        self.assertGreater(len(percents), 3,
                           f"the bar hardly moved: {percents}")
        self.assertEqual(max(percents), 100, "it never reached the end")

    def test_the_work_is_counted_in_the_audio_there_is(self):
        """Two episodes, one twice as long: the longer one is worth more of
        the bar, because it takes longer."""
        self.a_clip(seconds=1)
        other = self.show.add_episode("Le bruit du matin")
        self.a_clip(seconds=3, episode=other, name="matin.wav")
        seen = self.progress()
        self.run_step("publish_show")
        totals = {total for _done, total in seen if total and total > 10}
        # 1s + 3s of audio, read once and written four times over.
        self.assertEqual(totals, {4000 * (1 + 4)})

    def test_stop_reaches_the_middle_of_an_encode(self):
        """Before, Stop was read between episodes, so the one podcast nobody
        could interrupt was the one with an hour in a single episode."""
        self.a_clip(seconds=4)
        tasks = self.shell.tasks

        asked = []

        def stop_once_it_starts(task):
            # Once: cancelling is itself a change, so a listener that asks
            # again every time it hears one never stops asking.
            if task.total and task.total > 1 and task.done and not asked:
                asked.append(task.id)
                tasks.cancel(task.id)

        tasks.listen(stop_once_it_starts)
        self.run_step("publish_show")
        self.assertFalse(os.path.isfile(self.export_name()),
                         "a part-encoded MP3 was left behind as an export")
        self.assertFalse(os.path.isdir(self.out),
                         "it went on to publish what it had not finished")


class TestTheWayToTheFolder(PublishTestCase):
    """What was published is files, and the thing to do with them is upload
    them: the page says where they are and opens it."""

    def test_the_button_is_off_until_there_is_a_folder(self):
        self.assertFalse(self.plugin.reveal.isEnabled())

    def test_and_on_once_something_is_published(self):
        self.a_clip()
        self.show.set_show_field("publish_to", self.out)
        self.run_step("publish_show")
        self.plugin.show_changed()
        self.assertTrue(self.plugin.reveal.isEnabled())

    def test_asking_for_a_folder_that_is_not_there_says_so(self):
        self.plugin.open_the_folder()
        self.assertEqual(self.shell.said[-1], self.plugin.t("screen.not_yet"))


class TestTakingTheFolderBack(PublishTestCase):
    """Choosing could only ever name another folder.

    Going back to the podcast's own meant knowing that an empty field means
    the default, and emptying it in the show's form.
    """

    def test_it_publishes_inside_the_podcast_again(self):
        self.show.set_show_field("publish_to", self.out)
        self.plugin.show_changed()
        self.plugin.forget_the_folder()
        self.assertEqual(self.show.show_field("publish_to"), "")
        self.assertTrue(
            self.plugin.t("screen.where", folder=os.path.join(
                self.show.directory, "publish")) in self.plugin.state.text())

    def test_nothing_already_published_is_touched(self):
        self.a_clip()
        self.show.set_show_field("publish_to", self.out)
        self.run_step("publish_show")
        self.plugin.forget_the_folder()
        self.assertTrue(os.path.isfile(os.path.join(self.out, "feed.xml")))

    def test_the_others_are_told_where_it_publishes_now(self):
        self.show.set_show_field("publish_to", self.out)
        self.plugin.forget_the_folder()
        self.assertIn("show_changed",
                      [name for name, _data in self.shell.events])

    def test_it_is_off_while_the_podcast_publishes_into_itself(self):
        self.plugin.show_changed()
        self.assertFalse(self.plugin.forget.isEnabled())
        self.show.set_show_field("publish_to", self.out)
        self.plugin.show_changed()
        self.assertTrue(self.plugin.forget.isEnabled())


class TestItsButtonsAreMarked(PublishTestCase):
    """A plugin's page sits among the shell's, whose buttons all carry an
    icon: three bare words would look like a page from another
    application."""

    def test_each_one_carries_an_icon(self):
        for button in (self.plugin.choose, self.plugin.publish,
                       self.plugin.reveal, self.plugin.forget):
            self.assertFalse(button.icon().isNull(), button.text())

    def test_the_one_that_publishes_carries_the_step_s_own_mark(self):
        """The same mark the workflow draws beside Publish: what comes out
        of the button is a feed."""
        self.assertEqual(self.plugin.publish.property("icon_name"), "rss")


class TestWhatItAddsToTheWorkflow(PublishTestCase):
    def test_it_serves_the_shipped_publish_step(self):
        """One step, which is what it was: the files exporting wrote were
        read by nothing but publishing, and publishing refused to run until
        it had them."""
        declared = {a.id for result in self.manager.hook.podlibre_activities()
                    for a in result if a.provides == ("local_publish",)}
        self.assertEqual(declared, {"publish_show"})

    def test_it_is_a_step_of_the_show_rather_than_an_episode(self):
        """One feed covers every episode, and the folder they go in is a
        field on the show, so it is not an episode's to do."""
        declared = {a.id: a for result in
                    self.manager.hook.podlibre_activities() for a in result}
        self.assertEqual(declared["publish_show"].scope, W.SCOPE_SHOW)

    def test_it_offers_a_workflow_for_an_episode(self):
        offered = {w.id: w for result in self.manager.hook.podlibre_workflows()
                   for w in result}
        self.assertEqual(offered["local_publish.minimal"].activity_ids,
                         ("import_audio", "metadata"))

    def test_the_podcast_needs_no_workflow_from_a_plugin(self):
        """Describe it, work through its episodes, publish it: that is what
        making a podcast is, so Podlibre ships it rather than waiting for a
        plugin to suggest it."""
        self.assertEqual(W.SHOW_WORKFLOW.activity_ids,
                         ("show_metadata", "episodes", "publish_show"))

    def test_the_fields_belong_to_the_podcast(self):
        """Not to this installation: copy the folder and the address the
        files will have goes with it."""
        for key in ("publish_to", "base_url"):
            definition = self.show.catalogue.get(F.SHOW, key)
            self.assertIsNotNone(definition, key)
            self.assertEqual(definition.target, F.SHOW)


class TestLayingTheEpisodesOut(PublishTestCase):
    """The first half of publishing: one file per episode, beside its clips.

    Through the publish step, because that is the only way to ask for it. It
    was a step of its own and it was the same step -- see
    `test_it_serves_the_shipped_publish_step`.
    """

    def test_it_writes_one_file_where_podlibre_looks_for_it(self):
        self.a_clip()
        self.run_step("publish_show")
        self.assertTrue(os.path.isfile(self.export_name()))
        self.assertTrue(self.show.has_export(self.episode.id))

    def test_a_recording_made_faster_than_an_mp3_can_hold(self):
        """96 kHz is what a field recorder writes, and the mix was made at
        the first clip's own rate: the encoder refused it."""
        from pedalboard.io import AudioFile

        relative = os.path.join(self.episode.directory, "field.wav")
        path = os.path.join(self.show.directory, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with AudioFile(path, "w", samplerate=96000, num_channels=1) as handle:
            handle.write(np.zeros((1, 96000), dtype=np.float32))
        self.show.add_clip(self.episode.id, relative, 1000)

        self.run_step("publish_show")

        with AudioFile(self.export_name()) as handle:
            self.assertEqual(handle.samplerate, 48000)

    def test_and_then_publishes_what_it_wrote(self):
        """One click, both halves: exporting and publishing were two rows of
        the workflow for one action, and the first of them left the user with
        a folder of audio and a podcast that was still not published."""
        self.a_clip()
        self.show.set_show_field("publish_to", self.out)
        self.run_step("publish_show")
        self.assertTrue(os.path.isfile(self.export_name()))
        self.assertEqual(sorted(os.listdir(self.out)),
                         ["feed.xml", "le-son-du-silence.mp3"])

    def test_every_episode_with_audio_is_laid_out_in_one_go(self):
        """The reason this is the podcast's step and not an episode's: six
        episodes recorded is six files wanted, not six pages to visit."""
        self.a_clip()
        other = self.show.add_episode("Le bruit du matin")
        self.a_clip(episode=other, name="matin.wav")
        self.run_step("publish_show")
        self.assertTrue(self.show.has_export(self.episode.id))
        self.assertTrue(self.show.has_export(other.id))

    def test_an_episode_with_nothing_recorded_is_passed_over(self):
        """It has nothing to lay out; that is not a failure."""
        self.a_clip()
        silent = self.show.add_episode("Nothing yet")
        self.run_step("publish_show")
        self.assertTrue(self.show.has_export(self.episode.id))
        self.assertFalse(self.show.has_export(silent.id))

    def test_two_clips_come_out_end_to_end(self):
        from pedalboard.io import AudioFile

        self.a_clip(seconds=2, name="one.wav")
        self.a_clip(seconds=2, name="two.wav")
        self.run_step("publish_show")
        with AudioFile(self.export_name()) as handle:
            seconds = handle.frames / handle.samplerate
        self.assertAlmostEqual(seconds, 4.0, delta=0.2)

    def test_a_podcast_with_no_audio_at_all_says_so(self):
        """Once, and about publishing: there is nothing to say about an
        export that was never a step the user asked for."""
        self.run_step("publish_show")
        self.assertFalse(os.path.isfile(self.export_name()))
        self.assertEqual(self.shell.said,
                         [self.plugin.t("publish.nothing")])


class TestNotDoingItTwice(PublishTestCase):
    """An episode nobody has touched is not encoded again.

    It used to be: every episode with audio, every publish. A podcast with a
    back catalogue paid to re-encode all of it to change one word in the
    newest episode, and MP3 encoding is ~99% of what an export costs.
    """

    def exported_at(self, episode=None):
        """When the mixdown beside an episode was last written."""
        where = self.show.export_path((episode or self.episode).id)
        return os.stat(where).st_mtime_ns

    def stamp_beside(self, episode=None):
        folder = os.path.join(self.show.directory,
                              (episode or self.episode).directory)
        with open(os.path.join(folder, ".export-stamp"),
                  encoding="utf-8") as kept:
            return kept.read()

    def test_a_second_publish_leaves_the_export_alone(self):
        self.a_clip()
        self.run_step("publish_show")
        written = self.exported_at()
        self.run_step("publish_show")
        self.assertEqual(self.exported_at(), written)

    def test_but_a_clip_added_since_makes_it_again(self):
        self.a_clip(name="one.wav")
        self.run_step("publish_show")
        written = self.exported_at()
        self.a_clip(name="two.wav")
        self.run_step("publish_show")
        self.assertNotEqual(self.exported_at(), written)

    def test_and_so_does_a_recording_rewritten_under_its_own_name(self):
        """What a filter does: the show file says exactly what it said
        before, so only the file itself can tell you."""
        path = self.a_clip(name="take.wav")
        self.run_step("publish_show")
        written = self.exported_at()
        self.a_clip_over(path, seconds=3)
        self.run_step("publish_show")
        self.assertNotEqual(self.exported_at(), written)

    def test_the_one_that_changed_is_the_only_one_made_again(self):
        """The whole point at a thousand episodes: the cost of publishing is
        what changed, not what the podcast holds."""
        other = self.show.add_episode("Le bruit du matin")
        self.a_clip(name="one.wav")
        self.a_clip(episode=other, name="matin.wav")
        self.run_step("publish_show")
        kept, changed = self.exported_at(), self.exported_at(other)

        self.a_clip(episode=other, name="encore.wav")
        self.run_step("publish_show")
        self.assertEqual(self.exported_at(), kept)
        self.assertNotEqual(self.exported_at(other), changed)

    def test_an_export_from_before_the_stamp_existed_is_made_once_more(self):
        """There is no way to tell what it was made from, and the one thing
        worse than encoding an episode nobody touched is publishing one
        somebody did."""
        self.a_clip()
        self.run_step("publish_show")
        folder = os.path.join(self.show.directory, self.episode.directory)
        os.remove(os.path.join(folder, ".export-stamp"))
        written = self.exported_at()
        self.run_step("publish_show")
        self.assertNotEqual(self.exported_at(), written)

    def test_the_stamp_is_not_taken_for_the_export_itself(self):
        """`export.` is how Podlibre finds the mixdown, so the stamp is not
        called that: a second file answering to it would be published as the
        audio."""
        self.a_clip()
        self.run_step("publish_show")
        self.assertEqual(self.show.export_path(self.episode.id),
                         self.export_name())
        self.assertTrue(self.stamp_beside())

    def test_publishing_again_does_not_copy_the_files_again(self):
        """Once the encoding is skipped, copying every episode is the whole
        publish: a thousand files of fifty megabytes to put up one."""
        self.a_clip()
        self.show.set_show_field("publish_to", self.out)
        self.run_step("publish_show")
        there = os.path.join(self.out, "le-son-du-silence.mp3")
        copied = os.stat(there).st_mtime_ns
        self.run_step("publish_show")
        self.assertEqual(os.stat(there).st_mtime_ns, copied)

    def test_but_a_new_export_is_copied_over_the_old_one(self):
        from pedalboard.io import AudioFile

        self.a_clip(seconds=2, name="one.wav")
        self.show.set_show_field("publish_to", self.out)
        self.run_step("publish_show")
        there = os.path.join(self.out, "le-son-du-silence.mp3")

        self.a_clip(seconds=2, name="two.wav")
        self.run_step("publish_show")
        with AudioFile(there) as handle:
            seconds = handle.frames / handle.samplerate
        self.assertAlmostEqual(seconds, 4.0, delta=0.2)


class TestPublishingTheFolder(PublishTestCase):
    def setUp(self):
        super().setUp()
        self.a_clip()
        self.show.set_show_field("publish_to", self.out)
        self.show.set_show_field("base_url", "https://ondes.example/audio/")

    def published(self) -> list:
        return sorted(os.listdir(self.out))

    def test_it_writes_the_audio_and_the_feed_into_one_folder(self):
        self.run_step("publish_show")
        self.assertEqual(self.published(),
                         ["feed.xml", "le-son-du-silence.mp3"])

    def test_an_episode_whose_audio_was_taken_away_is_not_published(self):
        """Its export was still beside it, so it went on being published
        from a recording the episode no longer had."""
        other = self.show.add_episode("Micros de poche")
        self.a_clip(episode=other)
        self.run_step("publish_show")
        for clip in self.show.clips(other.id):
            self.show.remove_clip(clip.id)
        self.run_step("publish_show")
        self.assertEqual(
            [item.findtext("title") for item in self.channel().iter("item")],
            ["Le son du silence"])
        self.assertIsNone(self.show.export_path(other.id))

    def test_but_an_export_it_did_not_make_is_left_alone(self):
        """Another exporter's file, with no clips behind it and none of this
        plugin's stamps beside it, is not this plugin's to delete."""
        other = self.show.add_episode("Micros de poche")
        folder = os.path.join(self.show.directory, other.directory)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "export.ogg"), "wb") as handle:
            handle.write(b"OggS")
        self.run_step("publish_show")
        self.assertIsNotNone(self.show.export_path(other.id))

    def test_a_feed_that_cannot_be_written_leaves_the_last_one_alone(self):
        """The file was opened, and so emptied, before the feed was made:
        a failure left an empty feed where a good one had been."""
        self.run_step("publish_show")
        with open(os.path.join(self.out, "feed.xml"), "rb") as handle:
            before = handle.read()
        with mock.patch.object(feed, "build", side_effect=ValueError("no")):
            self.run_step("publish_show")
        with open(os.path.join(self.out, "feed.xml"), "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_the_feed_is_a_feed_a_reader_can_parse(self):
        self.run_step("publish_show")
        channel = self.channel()
        self.assertEqual(channel.findtext("title"), "Ondes Courtes")
        self.assertEqual(
            channel.findtext("itunes:author", namespaces=feed.NAMESPACES),
            "Benjamin")
        self.assertEqual(channel.find("item").findtext("title"),
                         "Le son du silence")

    def test_the_enclosure_points_where_the_files_will_be(self):
        self.run_step("publish_show")
        enclosure = self.channel().find("item/enclosure")
        self.assertEqual(enclosure.get("url"),
                         "https://ondes.example/audio/le-son-du-silence.mp3")
        self.assertEqual(int(enclosure.get("length")),
                         os.path.getsize(os.path.join(
                             self.out, "le-son-du-silence.mp3")))

    def test_it_publishes_whatever_is_there_as_what_it_is(self):
        """`export.` names the file and not its format, so audio another tool
        laid out is published as what it is rather than as an MP3 that will
        not play. An episode with no clips is not laid out again, which is
        what leaves the file alone."""
        other = self.show.add_episode("Le bruit du matin")
        folder = os.path.join(self.show.directory, other.directory)
        os.makedirs(folder, exist_ok=True)
        open(os.path.join(folder, "export.wav"), "wb").close()
        self.run_step("publish_show")
        self.assertIn("le-bruit-du-matin.wav", self.published())
        types = {e.get("type") for e in
                 self.channel().findall("item/enclosure")}
        self.assertEqual(types, {"audio/mpeg", "audio/x-wav"})

    def test_with_no_address_yet_the_names_stand_alone(self):
        """A folder you have not uploaded anywhere still has a working feed
        beside its files."""
        self.show.set_show_field("base_url", "")
        self.run_step("publish_show")
        self.assertEqual(self.channel().find("item/enclosure").get("url"),
                         "le-son-du-silence.mp3")

    def test_an_episode_with_no_guid_is_given_one(self):
        """A feed whose items have no guid is re-downloaded whole by every
        app each time a file name changes."""
        self.run_step("publish_show")
        self.assertEqual(self.show.field(F.EPISODE, self.episode.id, "guid"),
                         "ondes-courtes-le-son-du-silence")

    def test_a_field_a_plugin_invented_reaches_the_feed(self):
        """The promise `rss_tag` has made since the data model was written,
        kept by walking the catalogue instead of a list in the publisher."""
        self.show.register_fields([F.FieldDef(
            key="mood", target=F.EPISODE, type="text", owner="mood",
            rss_tag="podcast:mood", shared=True)])
        self.show.set_field(F.EPISODE, self.episode.id, "mood", "calm")
        self.run_step("publish_show")
        with open(os.path.join(self.out, "feed.xml"), encoding="utf-8") as h:
            self.assertIn("<podcast:mood>calm</podcast:mood>", h.read())

    def test_the_step_reads_as_done_once_the_feed_is_there(self):
        known = W.registry([a for result in
                            self.manager.hook.podlibre_activities()
                            for a in result])
        context = W.Context(self.show, None)
        self.assertFalse(known["publish_show"].is_complete(context))
        self.run_step("publish_show")
        context.invalidate()
        self.assertTrue(known["publish_show"].is_complete(context))

    def test_and_goes_back_to_undone_if_the_folder_is_emptied(self):
        """Derived from the folder, not remembered: a flag would go on saying
        published after somebody deleted it."""
        self.run_step("publish_show")
        shutil.rmtree(self.out)
        context = W.Context(self.show, None)
        known = W.registry([a for result in
                            self.manager.hook.podlibre_activities()
                            for a in result])
        self.assertFalse(known["publish_show"].is_complete(context))

    def test_with_no_folder_named_it_publishes_inside_the_podcast(self):
        """`publish` in the podcast's own folder. It refused to publish at all
        until somebody chose a folder, which is a question with an obvious
        right answer standing in front of the work."""
        self.show.set_show_field("publish_to", "")
        self.run_step("publish_show")
        self.assertEqual(
            sorted(os.listdir(os.path.join(self.show.directory, "publish"))),
            ["feed.xml", "le-son-du-silence.mp3"])

    def test_the_default_is_also_where_done_is_read_from(self):
        """Or the step would publish and go on reading as not published."""
        self.show.set_show_field("publish_to", "")
        known = W.registry([a for result in
                            self.manager.hook.podlibre_activities()
                            for a in result])
        context = W.Context(self.show, None)
        self.assertFalse(known["publish_show"].is_complete(context))
        self.run_step("publish_show")
        context.invalidate()
        self.assertTrue(known["publish_show"].is_complete(context))

    def test_what_the_field_names_is_read_inside_the_podcast_when_relative(self):
        """Which is what lets the default travel with the folder: `./publish/`
        means the same thing on whatever machine the podcast is copied to."""
        self.show.set_show_field("publish_to", "./site/")
        self.run_step("publish_show")
        self.assertTrue(os.path.isfile(
            os.path.join(self.show.directory, "site", "feed.xml")))

    def test_an_absolute_folder_is_left_where_it_points(self):
        self.show.set_show_field("publish_to", self.out)
        self.run_step("publish_show")
        self.assertTrue(os.path.isfile(os.path.join(self.out, "feed.xml")))


class TestTheFilesTheFeedPointsAt(PublishTestCase):
    """A field can hold a file instead of an address, and a listener's app
    cannot open `cover.png`.

    So it is published with the audio and the feed is given the address it
    will have. Before, an imported cover went into the feed as its path
    inside the podcast's folder: a relative URL to something never uploaded.
    """

    def setUp(self):
        super().setUp()
        self.a_clip()
        self.show.set_show_field("publish_to", self.out)
        self.show.set_show_field("base_url", "https://ondes.example/audio/")

    def a_file(self, relative: str, content: bytes = b"PNG") -> str:
        """A file inside the podcast's folder, as the importer leaves one."""
        path = os.path.join(self.show.directory, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(content)
        return relative

    def attribute_of(self, element, tag: str, attribute: str):
        found = element.find(tag, feed.NAMESPACES)
        return None if found is None else found.get(attribute)

    def href(self):
        return self.attribute_of(self.channel(), "itunes:image", "href")

    def episode_tag(self, tag: str, attribute: str):
        return self.attribute_of(self.channel().find("item"), tag, attribute)

    def test_a_cover_beside_the_podcast_is_published_with_it(self):
        self.show.set_show_field("image", self.a_file("cover.png"))
        self.run_step("publish_show")
        self.assertIn("image.png", sorted(os.listdir(self.out)))
        self.assertEqual(self.href(),
                         "https://ondes.example/audio/image.png")

    def test_and_holds_what_the_podcast_held(self):
        self.show.set_show_field("image", self.a_file("cover.png", b"ONDES"))
        self.run_step("publish_show")
        with open(os.path.join(self.out, "image.png"), "rb") as handle:
            self.assertEqual(handle.read(), b"ONDES")

    def test_an_episodes_own_files_go_too(self):
        folder = self.episode.directory
        self.show.set_fields(F.EPISODE, self.episode.id, {
            "image": self.a_file(os.path.join(folder, "14.png")),
            "transcript": self.a_file(os.path.join(folder, "14.vtt"),
                                      b"WEBVTT\n"),
            "chapters_url": self.a_file(os.path.join(folder, "14.json"),
                                        b"{}")})
        self.run_step("publish_show")
        self.assertEqual(
            sorted(os.listdir(self.out)),
            ["feed.xml",
             "le-son-du-silence-chapters_url.json",
             "le-son-du-silence-image.png",
             "le-son-du-silence-transcript.vtt",
             "le-son-du-silence.mp3"])
        base = "https://ondes.example/audio/le-son-du-silence-"
        self.assertEqual(self.episode_tag("itunes:image", "href"),
                         base + "image.png")
        self.assertEqual(self.episode_tag("podcast:transcript", "url"),
                         base + "transcript.vtt")
        self.assertEqual(self.episode_tag("podcast:chapters", "url"),
                         base + "chapters_url.json")

    def test_the_copy_is_named_after_the_field_and_not_the_file(self):
        """The folder is flat, and two `cover.png` are two covers."""
        other = self.show.add_episode("Le bruit du matin")
        self.a_clip(episode=other)
        for episode in (self.episode, other):
            self.show.set_field(
                F.EPISODE, episode.id, "image",
                self.a_file(os.path.join(episode.directory, "cover.png"),
                            episode.slug.encode()))
        self.run_step("publish_show")
        for episode in (self.episode, other):
            where = os.path.join(self.out, f"{episode.slug}-image.png")
            with open(where, "rb") as handle:
                self.assertEqual(handle.read(), episode.slug.encode())

    def test_a_cover_somebody_else_hosts_keeps_pointing_at_them(self):
        """A URL is an address, not a file: artwork on a CDN stays there."""
        self.show.set_show_field("image", "https://cdn.example/art.png")
        self.run_step("publish_show")
        self.assertEqual(self.href(), "https://cdn.example/art.png")
        self.assertEqual(sorted(os.listdir(self.out)),
                         ["feed.xml", "le-son-du-silence.mp3"])

    def test_a_page_a_field_points_at_is_not_a_file_either(self):
        self.show.set_show_field("link", "https://ondes.example/")
        self.run_step("publish_show")
        self.assertEqual(self.channel().findtext("link"),
                         "https://ondes.example/")

    def test_a_path_that_names_no_file_is_published_as_it_stands(self):
        """Publishing cannot invent it, and the broken link stays visible."""
        self.show.set_show_field("image", "cover.png")
        self.run_step("publish_show")
        self.assertEqual(self.href(), "cover.png")
        self.assertEqual(sorted(os.listdir(self.out)),
                         ["feed.xml", "le-son-du-silence.mp3"])

    def test_a_cover_from_elsewhere_on_this_machine_is_published_too(self):
        """An absolute path is still a file somebody chose."""
        outside = os.path.join(self.tmp, "art.png")
        with open(outside, "wb") as handle:
            handle.write(b"PNG")
        self.show.set_show_field("image", outside)
        self.run_step("publish_show")
        self.assertEqual(self.href(),
                         "https://ondes.example/audio/image.png")
        self.assertTrue(os.path.isfile(os.path.join(self.out, "image.png")))

    def test_with_no_address_yet_the_name_stands_alone(self):
        """A folder nobody uploaded still has a feed beside its files."""
        self.show.set_show_field("base_url", "")
        self.show.set_show_field("image", self.a_file("cover.png"))
        self.run_step("publish_show")
        self.assertEqual(self.href(), "image.png")

    def test_publishing_again_does_not_copy_it_again(self):
        """A back catalogue of covers is the whole publish, for nothing."""
        self.show.set_show_field("image", self.a_file("cover.png"))
        self.run_step("publish_show")
        there = os.path.join(self.out, "image.png")
        copied = os.stat(there).st_mtime_ns
        self.run_step("publish_show")
        self.assertEqual(os.stat(there).st_mtime_ns, copied)

    def test_but_a_cover_changed_since_is_copied_over_the_old_one(self):
        self.show.set_show_field("image", self.a_file("cover.png", b"OLD"))
        self.run_step("publish_show")
        self.a_file("cover.png", b"NEWER THAN BEFORE")
        self.run_step("publish_show")
        with open(os.path.join(self.out, "image.png"), "rb") as handle:
            self.assertEqual(handle.read(), b"NEWER THAN BEFORE")

    def test_a_field_a_plugin_invented_is_published_the_same_way(self):
        """Which fields hold files is the catalogue's type and not a list
        here, so a plugin's own field is published the same way."""
        self.show.register_fields([F.FieldDef(
            key="artwork", target=F.SHOW, type="image", owner="art",
            rss_tag="podcast:artwork", shared=True)])
        self.show.set_show_field("artwork", self.a_file("square.png"))
        self.run_step("publish_show")
        self.assertIn("artwork.png", sorted(os.listdir(self.out)))
        # As text: only the tags RSS puts in an attribute are in the
        # writer's table, and either way it is the published address.
        artwork = self.channel().find("podcast:artwork", feed.NAMESPACES)
        self.assertEqual(artwork.text,
                         "https://ondes.example/audio/artwork.png")
