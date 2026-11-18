"""The RSS Import plugin's parser.

Parsing is tested on its own, against a saved document: no network, no show
file, no window. `feed.py` reads the field catalogue and nothing else of
Podlibre, which is what lets it be tested this way and what keeps the awkward
part of podcast feeds -- the dialects, the missing tags, the durations in three
shapes -- away from everything else.

The plugin itself is tested in test_rss_import_plugin.py, loaded the way
Podlibre loads it.

    python -m unittest discover -s tests
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))

from podlibre import fields as F                         # noqa: E402
from rss_import import feed                              # noqa: E402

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
    <itunes:category text="Society &amp; Culture">
      <itunes:category text="Documentary"/>
    </itunes:category>
    <itunes:category text="Arts"/>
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
      <podcast:season name="Deuxième saison">2</podcast:season>
      <podcast:location>Brest</podcast:location>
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
        self.assertIs(self.show["explicit"], False)
        self.assertEqual(self.show["show_type"], "episodic")

    def test_it_reads_podcasting_2_as_well(self):
        self.assertEqual(self.show["podcast_guid"],
                         "9b0c4b2a-7f51-5c3e-9a7e-1f2d3c4b5a69")
        self.assertIs(self.show["locked"], True)
        self.assertEqual(self.show["funding"], "https://ondescourtes.fr/soutenir")
        self.assertEqual(self.show["medium"], "podcast")

    def test_a_subcategory_is_folded_into_its_parent(self):
        """Apple nests one deep and reads it nowhere else. The catalogue keeps
        the pair joined, which is what the publisher writes back out."""
        self.assertEqual(self.show["category"],
                         [f"Society & Culture{F.SUBCATEGORY}Documentary",
                          "Arts"])

    def test_every_key_is_a_podlibre_field(self):
        """The parser's output goes straight into the catalogue, unmapped."""
        catalogue = F.Catalogue(F.shipped_fields())
        for key in self.show:
            self.assertIsNotNone(catalogue.get(F.SHOW, key), key)
        for key in self.episodes[0]:
            if key in feed.AUDIO:
                continue        # instructions for the download, not fields
            self.assertIsNotNone(catalogue.get(F.EPISODE, key), key)

    def test_a_tag_the_catalogue_does_not_name_is_not_invented(self):
        """`podcast:location` is in the feed and in no layer of the model, so
        there is nowhere to put it. A parser with its own table of tags had to
        be told that; one reading the catalogue cannot get it wrong."""
        self.assertNotIn("episode_location", self.episodes[0])
        self.assertNotIn("location", self.episodes[0])

    def test_and_one_it_names_by_an_attribute_is_read_from_it(self):
        """`podcast:season/@name`, which the catalogue spells out itself."""
        self.assertEqual(self.episodes[0]["season_name"], "Deuxième saison")

    def test_the_feeds_own_id_is_a_shipped_field(self):
        """So an importer needs no field of its own for it, and a show that
        came from a feed keeps its episodes' identity when it is published
        again."""
        self.assertEqual(self.episodes[0]["guid"], "oc-014")

    def test_durations_come_in_three_shapes(self):
        self.assertEqual(self.episodes[0]["duration"], 38 * 60 + 4)   # 38:04
        self.assertEqual(self.episodes[1]["duration"], 2479)          # seconds
        self.assertEqual(self.episodes[2]["duration"], 3775)          # 1:02:55

    def test_a_date_becomes_iso_in_utc(self):
        """`Sat, 12 Sep 2026 08:00:00 +0200` is six in the morning in UTC,
        which is the shape the rest of Podlibre stores a date in -- see
        `_date`, and the round trip below, which is what made it matter."""
        self.assertEqual(self.episodes[0]["pub_date"], "2026-09-12T06:00:00")

    def test_the_richer_description_wins(self):
        self.assertIn("<p>", self.episodes[0]["description"])

    def test_and_a_channel_with_no_description_has_its_summary_read(self):
        without = FEED.replace(
            "<description>L'émission qui écoute le silence.</description>",
            "<itunes:summary>Le silence, écouté.</itunes:summary>")
        self.assertEqual(feed.parse(without)["show"]["description"],
                         "Le silence, écouté.")

    def test_a_number_is_a_number_and_a_url_is_a_string(self):
        """The type comes from the catalogue, not from the shape of the text."""
        self.assertEqual(self.episodes[0]["episode_number"], 14)
        self.assertEqual(self.episodes[0]["transcript"],
                         "https://ondescourtes.fr/14.vtt")

    def test_an_episode_with_no_audio_is_still_an_episode(self):
        self.assertNotIn("audio_url", self.episodes[2])
        self.assertEqual(self.episodes[2]["title"], "Hors-série : Radio Campus")

    def test_what_the_feed_is_silent_about_is_absent_rather_than_empty(self):
        """An import writes what it found over what is in the show, so a field
        the feed does not mention must not arrive as an empty one."""
        self.assertNotIn("subtitle", self.episodes[1])
        self.assertNotIn("complete", self.show)

    def test_a_feed_that_is_not_one_says_so(self):
        for bad in ("<html><body>hello</body></html>", "not xml at all"):
            with self.subTest(bad), self.assertRaises(feed.NotAFeed):
                feed.parse(bad)

    def test_one_broken_item_does_not_cost_the_others(self):
        broken = FEED.replace("<title>Micros de poche</title>", "<title></title>")
        self.assertEqual(len(feed.parse(broken)["episodes"]), 3)

    def test_a_choice_is_read_however_the_feed_capitalised_it(self):
        said = FEED.replace("<itunes:type>episodic</itunes:type>",
                            "<itunes:type>Episodic</itunes:type>")
        self.assertEqual(feed.parse(said)["show"]["show_type"], "episodic")

    def test_and_one_the_field_does_not_offer_is_left_out(self):
        """Writing it would be refused, and one refused field stopped the
        whole import partway through."""
        said = FEED.replace("<itunes:type>episodic</itunes:type>",
                            "<itunes:type>weekly</itunes:type>")
        self.assertNotIn("show_type", feed.parse(said)["show"])

    def test_the_audio_filename_comes_from_the_url(self):
        self.assertEqual(
            feed.file_name(self.episodes[0]["audio_url"], "14"), "14.mp3")

    def test_a_url_with_no_filename_falls_back_to_the_type(self):
        self.assertEqual(
            feed.file_name("https://x.example/stream?id=4", "pilot",
                           "audio/mp4"), "pilot.m4a")

    def test_and_with_no_type_either_it_is_called_an_mp3(self):
        """Which is what a podcast enclosure almost always is, and what the
        downloader asks for when the job it is doing is the audio."""
        self.assertEqual(
            feed.file_name("https://x.example/stream?id=4", "pilot",
                           default=".mp3"), "pilot.mp3")


class TestWhatThePublisherWritesComesBack(unittest.TestCase):
    """Read by `rss_tag`, written by `rss_tag`: a feed imported and published
    again should say what it said.

    This is the whole argument for taking the mapping from the catalogue
    rather than keeping a table here, so it is worth one test that actually
    does it. It reaches into the other bundled plugin, which the plugins
    themselves may not do -- a test may, and this is the seam where the two
    halves meet.

    It earned its place at once: it found that a date with an offset was
    written as no date at all.
    """

    def written(self, values: dict, target: str) -> list:
        """What the publisher hands its writer: the catalogue's tags, types
        and whatever the show holds for them."""
        catalogue = F.Catalogue(F.shipped_fields())
        return [(one.rss_tag, one.type, values.get(one.key))
                for one in catalogue.exportable(target)]

    def setUp(self):
        from local_publish import feed as publishing

        parsed = feed.parse(FEED)
        self.before = parsed["episodes"][0]
        xml = publishing.build(
            self.written(parsed["show"], F.SHOW),
            [{"fields": self.written(self.before, F.EPISODE),
              "enclosure": {"url": self.before["audio_url"],
                            "length": self.before["audio_bytes"],
                            "type": self.before["audio_type"]}}])
        self.again = feed.parse(xml)
        self.show = parsed["show"]

    def test_every_field_of_the_channel_survives(self):
        self.assertEqual(self.again["show"], self.show)

    def test_and_every_field_of_an_episode(self):
        self.assertEqual(self.again["episodes"][0], self.before)


class TestAnOlderFeed(unittest.TestCase):
    """The shapes that were conventional before iTunes' namespace was."""

    def test_the_cover_can_be_an_image_element(self):
        older = """<rss version="2.0"><channel>
          <title>Radio Campus</title>
          <image><url>https://campus.example/cover.png</url></image>
          <item><title>One</title></item>
        </channel></rss>"""
        self.assertEqual(feed.parse(older)["show"]["image"],
                         "https://campus.example/cover.png")


if __name__ == "__main__":
    unittest.main()
