"""Writing a feed, read back as XML.

Reading it back is the test that matters. A feed writer checked against
strings it was expected to contain is a writer that agrees with itself: it
caught both real bugs here -- categories written as element text, which every
directory ignores, and a second category overwriting the first.

Read with `ElementTree`, which knows nothing about podcasts: a tag carried in
an attribute and a tag carried in text look alike in the document's source
and are different things to anything that parses it.
"""
import os
import sys
import unittest
from xml.etree import ElementTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins"))

from podlibre import fields as F                            # noqa: E402
from local_publish import feed                              # noqa: E402

NS = feed.NAMESPACES

SHOW = [
    ("title", "text", "Ondes Courtes"),
    ("description", "longtext", "Short waves, long talks."),
    ("link", "url", "https://ondes.example"),
    ("language", "text", "fr"),
    ("itunes:author", "text", "Benjamin"),
    ("itunes:owner/itunes:name", "text", "Benjamin"),
    ("itunes:owner/itunes:email", "email", "b@example.org"),
    ("itunes:image", "image", "https://ondes.example/cover.jpg"),
    ("itunes:category", "list", ["Technology", "News"]),
    ("itunes:explicit", "bool", False),
    ("podcast:locked", "bool", True),
]

EPISODE = {
    "fields": [
        ("title", "text", "Le son du silence"),
        ("description", "html", "<p>What silence sounds like.</p>"),
        ("guid", "text", "ondes-le-son-du-silence"),
        ("pubDate", "date", "2026-10-11"),
        ("itunes:duration", "duration", 3723),
        ("itunes:episode", "number", 4),
        ("itunes:explicit", "bool", True),
        ("podcast:transcript", "url", "https://ondes.example/4.vtt"),
    ],
    "enclosure": {"url": "https://ondes.example/le-son-du-silence.mp3",
                  "length": 4_210_000, "type": "audio/mpeg"},
}


class TestTheDocument(unittest.TestCase):
    def setUp(self):
        self.xml = feed.build(SHOW, [EPISODE])

    def test_it_is_a_feed(self):
        self.assertTrue(self.xml.startswith('<?xml version="1.0"'))
        self.assertIn('<rss', self.xml)
        self.assertIn("<channel>", self.xml)

    def test_each_namespace_is_declared_once(self):
        """Declaring one twice is not XML, and a feed that will not parse is
        worse than a feed missing a tag."""
        for prefix in ("itunes", "podcast"):
            self.assertEqual(self.xml.count(f'xmlns:{prefix}='), 1, prefix)

    def test_a_field_with_no_value_is_not_written(self):
        empty = feed.build([("title", "text", "S"),
                            ("itunes:author", "text", None),
                            ("copyright", "text", "")], [])
        self.assertNotIn("itunes:author", empty)
        self.assertNotIn("copyright", empty)

    def test_it_reads_in_the_order_a_feed_is_written_in(self):
        """The catalogue hands fields over alphabetically, and a channel
        starting `itunes:author` before `title` reads like a mistake."""
        order = [line.strip() for line in self.xml.splitlines()
                 if line.strip().startswith("<")]
        titles = [n for n, line in enumerate(order)
                  if line.startswith("<title>")]
        authors = [n for n, line in enumerate(order)
                   if line.startswith("<itunes:author>")]
        self.assertLess(titles[0], authors[0])

    def test_a_tag_it_has_never_heard_of_still_gets_written(self):
        """Ordering known tags must not drop the ones it does not know."""
        xml = feed.build([("title", "text", "S"),
                          ("podcast:mood", "text", "calm")], [])
        self.assertIn("<podcast:mood>calm</podcast:mood>", xml)

    def test_it_says_what_wrote_it(self):
        self.assertIn("<generator>Podlibre</generator>", self.xml)


class TestItReadsBackAsWhatWentIn(unittest.TestCase):
    """Parsed as XML, by something that knows nothing about podcasts."""

    def setUp(self):
        root = ElementTree.fromstring(feed.build(SHOW, [EPISODE]))
        self.channel = root.find("channel")
        self.item = self.channel.find("item")

    def test_the_show(self):
        self.assertEqual(self.channel.findtext("title"), "Ondes Courtes")
        self.assertEqual(self.channel.findtext("link"), "https://ondes.example")
        self.assertEqual(self.channel.findtext("itunes:author", namespaces=NS),
                         "Benjamin")

    def test_the_owner_is_one_element_with_two_children(self):
        owner = self.channel.findall("itunes:owner", NS)
        self.assertEqual(len(owner), 1, "the owner was written twice")
        self.assertEqual(owner[0].findtext("itunes:name", namespaces=NS),
                         "Benjamin")
        self.assertEqual(owner[0].findtext("itunes:email", namespaces=NS),
                         "b@example.org")

    def test_an_image_is_an_attribute_not_text(self):
        image = self.channel.find("itunes:image", NS)
        self.assertEqual(image.get("href"), "https://ondes.example/cover.jpg")
        self.assertFalse((image.text or "").strip(),
                         "the url is in the text, where no reader looks")

    def test_every_category_survives_and_in_its_attribute(self):
        """Both bugs the round trip caught, in one test: a category written as
        element text is ignored by every directory, and the second category
        overwrote the first."""
        found = self.channel.findall("itunes:category", NS)
        self.assertEqual([c.get("text") for c in found],
                         ["Technology", "News"])

    def test_a_subcategory_is_nested_the_way_apple_reads_it(self):
        """The catalogue keeps "Arts > Books" as one value, because a field
        holds values and not trees. Apple reads a subcategory nowhere but
        inside its category, so this is where it becomes one."""
        feed_text = feed.build(
            [("itunes:category", "list", ["Arts > Books", "Technology"])], [])
        channel = ElementTree.fromstring(feed_text).find("channel")
        found = channel.findall("itunes:category", NS)
        self.assertEqual([c.get("text") for c in found], ["Arts", "Technology"])
        inside = found[0].findall("itunes:category", NS)
        self.assertEqual([c.get("text") for c in inside], ["Books"])
        self.assertEqual(found[1].findall("itunes:category", NS), [],
                         "a category with no subcategory gains nothing")

    def test_booleans_both_ways(self):
        self.assertEqual(self.channel.findtext("itunes:explicit",
                                               namespaces=NS), "no")
        self.assertEqual(self.channel.findtext("podcast:locked",
                                               namespaces=NS), "yes")

    def test_the_episode(self):
        self.assertEqual(self.item.findtext("title"), "Le son du silence")
        self.assertEqual(self.item.findtext("guid"), "ondes-le-son-du-silence")
        self.assertEqual(self.item.findtext("itunes:episode", namespaces=NS),
                         "4")

    def test_the_duration_is_written_as_a_clock(self):
        self.assertEqual(self.item.findtext("itunes:duration", namespaces=NS),
                         "1:02:03")

    def test_the_date_is_one_a_reader_can_parse(self):
        """RFC 822, not the ISO date the field holds. A feed reader that
        cannot parse the date drops the episode or shows it undated."""
        from email.utils import parsedate_to_datetime

        read = parsedate_to_datetime(self.item.findtext("pubDate"))
        self.assertEqual(read.strftime("%Y-%m-%d"), "2026-10-11")

    def test_the_enclosure(self):
        enclosure = self.item.find("enclosure")
        self.assertEqual(enclosure.get("url"),
                         "https://ondes.example/le-son-du-silence.mp3")
        self.assertEqual(enclosure.get("length"), "4210000")
        self.assertEqual(enclosure.get("type"), "audio/mpeg")

    def test_a_podcasting_2_tag_that_carries_a_url(self):
        self.assertEqual(
            self.item.find("podcast:transcript", NS).get("url"),
            "https://ondes.example/4.vtt")


class TestTheAwkwardShapes(unittest.TestCase):
    def test_an_attribute_on_an_element_of_its_own(self):
        xml = feed.build([("title", "text", "S")],
                         [{"fields": [("podcast:season/@name", "text", "One")]}])
        self.assertIn('name="One"', xml)

    def test_an_episode_with_no_audio_is_still_in_the_feed(self):
        """A feed that silently drops an episode is worse than one with a
        gap somebody can see."""
        xml = feed.build([("title", "text", "S")],
                         [{"fields": [("title", "text", "Draft")]}])
        self.assertIn("<title>Draft</title>", xml)
        self.assertNotIn("<enclosure", xml)

    def test_a_duration_of_less_than_an_hour_has_no_hours_in_it(self):
        """Spelled by the catalogue, which owns the type -- the feed, the
        import page and a bookmark's timecode had a copy each."""
        xml = feed.build([], [{"fields": [("itunes:duration", "duration", 125)]}])
        self.assertIn("<itunes:duration>2:05</itunes:duration>", xml)
        self.assertEqual(F.spoken(3723), "1:02:03")

    def test_and_a_duration_that_is_not_a_number_is_left_out(self):
        self.assertEqual(F.spoken("about an hour"), "")
        xml = feed.build([], [{"fields": [("itunes:duration", "duration",
                                           "about an hour")]}])
        self.assertNotIn("itunes:duration", xml)

    def test_a_date_it_cannot_read_is_left_out_rather_than_guessed(self):
        self.assertEqual(feed.rfc_822("sometime last spring"), "")
        self.assertEqual(feed.rfc_822(""), "")

    def test_a_tag_in_no_namespace_we_know_keeps_its_own_name(self):
        xml = feed.build([("title", "text", "S"),
                          ("atom:link", "url", "https://e.org/feed.xml")], [])
        self.assertIn("link", xml)
