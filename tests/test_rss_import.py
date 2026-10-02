"""Tests for the RSS Import plugin.

Two halves. The parser is tested on its own against saved documents — no
network, no show, no plugin host. Then the whole plugin is run for real: loaded
into a worker process, talking to a supervisor, writing into a show file.

The second half is the one that matters for the architecture. If a plugin
written only against the public API can import a podcast, the claim that the
public API carries real work is true.

    python -m unittest discover -s tests
"""
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins", "rss_import"))

import feed                                              # noqa: E402
from podlibre import capabilities as C                   # noqa: E402
from podlibre import fields as F                         # noqa: E402
from podlibre.show import Show                           # noqa: E402
from podlibre.supervisor import PluginProcess            # noqa: E402

PLUGIN_DIR = os.path.join(ROOT, "plugins", "rss_import")

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0"
     xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>Ondes Courtes</title>
    <link>https://ondescourtes.fr/</link>
    <description>L'émission qui écoute le silence.</description>
    <language>fr</language>
    <copyright>CC BY-SA 4.0</copyright>
    <itunes:author>Camille Roux</itunes:author>
    <itunes:owner>
      <itunes:name>Camille Roux</itunes:name>
      <itunes:email>camille@ondescourtes.fr</itunes:email>
    </itunes:owner>
    <itunes:image href="https://ondescourtes.fr/cover.jpg"/>
    <itunes:category text="Society &amp; Culture"/>
    <itunes:category text="Documentary"/>
    <itunes:explicit>no</itunes:explicit>
    <itunes:type>episodic</itunes:type>
    <podcast:guid>9b0c4b2a-7f51-5c3e-9a7e-1f2d3c4b5a69</podcast:guid>
    <podcast:locked>yes</podcast:locked>
    <podcast:funding url="https://ondescourtes.fr/soutenir">Soutenir</podcast:funding>
    <podcast:medium>podcast</podcast:medium>

    <item>
      <title>Le son du silence</title>
      <guid isPermaLink="false">oc-014</guid>
      <pubDate>Sat, 12 Sep 2026 08:00:00 +0200</pubDate>
      <description>Une pièce vide, et ce qu'on y entend.</description>
      <content:encoded>&lt;p&gt;Une pièce vide.&lt;/p&gt;</content:encoded>
      <itunes:duration>38:04</itunes:duration>
      <itunes:episode>14</itunes:episode>
      <itunes:season>2</itunes:season>
      <itunes:episodeType>full</itunes:episodeType>
      <podcast:transcript url="https://ondescourtes.fr/14.vtt" type="text/vtt"/>
      <podcast:chapters url="https://ondescourtes.fr/14.json" type="application/json+chapters"/>
      <enclosure url="https://ondescourtes.fr/audio/14.mp3" length="36582912" type="audio/mpeg"/>
    </item>

    <item>
      <title>Micros de poche</title>
      <guid>oc-013</guid>
      <pubDate>Sat, 29 Aug 2026 08:00:00 +0200</pubDate>
      <itunes:duration>2479</itunes:duration>
      <enclosure url="https://ondescourtes.fr/audio/13.mp3" length="39812000" type="audio/mpeg"/>
    </item>

    <item>
      <title>Hors-série : Radio Campus</title>
      <guid>oc-012</guid>
      <itunes:duration>1:02:55</itunes:duration>
    </item>
  </channel>
</rss>
"""


class TestParsing(unittest.TestCase):
    """The parser alone: no network, no show file, no process."""

    def setUp(self):
        self.parsed = feed.parse(FEED)
        self.show = self.parsed["show"]
        self.episodes = self.parsed["episodes"]

    def test_it_reads_the_itunes_vocabulary(self):
        self.assertEqual(self.show["title"], "Ondes Courtes")
        self.assertEqual(self.show["author"], "Camille Roux")
        self.assertEqual(self.show["owner_email"], "camille@ondescourtes.fr")
        self.assertEqual(self.show["image"], "https://ondescourtes.fr/cover.jpg")
        self.assertEqual(self.show["category"], ["Society & Culture", "Documentary"])
        self.assertIs(self.show["explicit"], False)

    def test_it_reads_podcasting_2_as_well(self):
        self.assertEqual(self.show["podcast_guid"],
                         "9b0c4b2a-7f51-5c3e-9a7e-1f2d3c4b5a69")
        self.assertIs(self.show["locked"], True)
        self.assertEqual(self.show["funding"], "https://ondescourtes.fr/soutenir")
        self.assertEqual(self.show["medium"], "podcast")

    def test_every_key_is_a_podlibre_field(self):
        """The parser's output goes straight into the catalogue, unmapped."""
        catalogue = F.Catalogue(F.shipped_fields())
        for key in self.show:
            self.assertIsNotNone(catalogue.get(F.SHOW, key), key)
        for key in self.episodes[0]:
            if key.startswith("audio_") or key == "guid":
                continue        # instructions for the download, not fields
            self.assertIsNotNone(catalogue.get(F.EPISODE, key), key)

    def test_durations_come_in_three_shapes(self):
        self.assertEqual(self.episodes[0]["duration"], 38 * 60 + 4)   # 38:04
        self.assertEqual(self.episodes[1]["duration"], 2479)          # seconds
        self.assertEqual(self.episodes[2]["duration"], 3775)          # 1:02:55

    def test_a_date_becomes_iso(self):
        self.assertTrue(self.episodes[0]["pub_date"].startswith("2026-09-12T08:00"))

    def test_the_richer_description_wins(self):
        self.assertIn("<p>", self.episodes[0]["description"])

    def test_an_episode_with_no_audio_is_still_an_episode(self):
        self.assertNotIn("audio_url", self.episodes[2])
        self.assertEqual(self.episodes[2]["title"], "Hors-série : Radio Campus")

    def test_a_feed_that_is_not_one_says_so(self):
        for bad in ("<html><body>hello</body></html>", "not xml at all"):
            with self.subTest(bad), self.assertRaises(feed.NotAFeed):
                feed.parse(bad)

    def test_one_broken_item_does_not_cost_the_others(self):
        broken = FEED.replace("<title>Micros de poche</title>", "<title></title>")
        self.assertEqual(len(feed.parse(broken)["episodes"]), 3)

    def test_the_audio_filename_comes_from_the_url(self):
        self.assertEqual(feed.audio_filename(self.episodes[0]), "14.mp3")

    def test_a_url_with_no_filename_falls_back_to_the_type(self):
        self.assertEqual(
            feed.audio_filename({"audio_url": "https://x.example/stream?id=4",
                                 "audio_type": "audio/mp4"}, "pilot"),
            "pilot.m4a")


class FakeHTTP:
    """Serves the feed, and bytes for anything else."""

    def __init__(self):
        self.fetched = []

    def get(self, url, **kw):
        self.fetched.append(url)

        class Response:
            status_code = 200
            headers = {"content-type": "application/rss+xml"}
            text = FEED if url.endswith(".xml") else "not a feed"
            content = b"ID3 fake audio bytes"

            def iter_content(self, chunk_size=0):
                if url.endswith(".xml"):
                    return iter([FEED.encode("utf-8")])
                return iter([b"ID3 ", b"fake audio bytes"])

        return Response()


class TestTheWholePlugin(unittest.TestCase):
    """The plugin, in its own process, writing into a real show."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-rss-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Ondes Courtes"), "")
        self.addCleanup(self.show.close)
        self.http = FakeHTTP()

        self.worker = PluginProcess(
            PLUGIN_DIR, show=self.show, bundled=True,
            gate=C.default_gate(transport=self.http))
        self.addCleanup(self.worker.stop)
        self.loaded = self.worker.start()
        self.show.register_fields(self.worker.manifest.fields)

    FEED_URL = "https://ondescourtes.fr/feed.xml"

    def test_it_loads_with_only_what_it_asked_for(self):
        self.assertEqual(self.loaded["id"], "rss_import")
        self.assertEqual(set(self.loaded["permissions"]), {"files", "network"})
        self.assertIn("rss_import.read_feed", self.loaded["commands"])

    def test_reading_a_feed_writes_nothing(self):
        found = self.worker.call("rss_import.read_feed", url=self.FEED_URL)
        self.assertEqual(found["counts"]["episodes"], 3)
        self.assertEqual(found["counts"]["with_transcript"], 1)
        self.assertEqual(found["counts"]["without_audio"], 1)
        self.assertEqual(self.show.episodes(), [],
                         "reading a feed must not import it")

    def test_importing_writes_the_show_and_its_episodes(self):
        result = self.worker.call("rss_import.import_episodes",
                                  url=self.FEED_URL, with_audio=False)
        self.assertEqual(result["episodes"], 3)

        self.assertEqual(self.show.show_field("title"), "Ondes Courtes")
        self.assertEqual(self.show.show_field("author"), "Camille Roux")
        self.assertEqual(self.show.show_field("source_feed"), self.FEED_URL)
        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Le son du silence", "Micros de poche",
                          "Hors-série : Radio Campus"])

    def test_podcasting_2_fields_survive_the_round_trip(self):
        self.worker.call("rss_import.import_episodes", url=self.FEED_URL,
                         with_audio=False)
        first = self.show.episodes()[0]
        self.assertEqual(self.show.field(F.EPISODE, first.id, "transcript"),
                         "https://ondescourtes.fr/14.vtt")
        self.assertEqual(self.show.field(F.EPISODE, first.id, "chapters_url"),
                         "https://ondescourtes.fr/14.json")
        self.assertEqual(self.show.field(F.EPISODE, first.id, "duration"), 2284)
        self.assertIs(self.show.show_field("locked"), True)

    def test_the_feed_s_own_id_is_kept(self):
        """So a later re-import can tell what it already has."""
        self.worker.call("rss_import.import_episodes", url=self.FEED_URL,
                         with_audio=False)
        first = self.show.episodes()[0]
        self.assertEqual(self.show.field(F.EPISODE, first.id, "source_guid"),
                         "oc-014")

    def test_only_the_chosen_episodes_are_taken(self):
        result = self.worker.call("rss_import.import_episodes",
                                  url=self.FEED_URL, guids=["oc-013"],
                                  with_audio=False)
        self.assertEqual(result["episodes"], 1)
        self.assertEqual([e.title for e in self.show.episodes()],
                         ["Micros de poche"])

    def test_audio_lands_in_the_episode_s_folder(self):
        result = self.worker.call("rss_import.import_episodes",
                                  url=self.FEED_URL, with_audio=True)
        self.assertEqual(result["audio_files"], 2)      # the third has none

        first = self.show.episodes()[0]
        landed = os.path.join(self.show.directory, first.directory, "14.mp3")
        self.assertTrue(os.path.isfile(landed))
        with open(landed, "rb") as handle:
            self.assertEqual(handle.read(), b"ID3 fake audio bytes")

    def test_the_bytes_never_went_through_the_plugin(self):
        """A plugin names a URL and a path; the supervisor moves the bytes."""
        self.worker.call("rss_import.import_episodes", url=self.FEED_URL,
                         with_audio=True)
        self.assertIn("https://ondescourtes.fr/audio/14.mp3", self.http.fetched)

    def test_it_cannot_write_outside_the_show(self):
        """The audio path is checked by the gate, not trusted from the plugin."""
        ctx_files = self.worker._ctx.files
        with self.assertRaises(C.Denied):
            ctx_files.path("../../../tmp/escaped.mp3")


if __name__ == "__main__":
    unittest.main()
