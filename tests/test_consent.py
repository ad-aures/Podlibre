"""Tests for :mod:`podlibre.consent` — what the user allowed each plugin."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre.consent import Consent                     # noqa: E402
from podlibre.manifest import parse                      # noqa: E402

PLUGIN = """
[plugin]
id = "rss_import"
name = "RSS Import"
version = "{version}"
api = "1"

[permissions]
{permissions}
"""


def manifest(permissions='network = ["*"]\nfiles = ["show"]', version="1.0.0"):
    return parse(PLUGIN.format(permissions=permissions, version=version))


class ConsentTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-consent-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.consent = Consent(os.path.join(self.tmp, "consent.json"))


class TestAsking(ConsentTestCase):
    def test_a_new_plugin_is_asked_about_everything(self):
        self.assertEqual(set(self.consent.needs_asking(manifest())),
                         {"files", "network"})

    def test_a_plugin_asking_for_nothing_is_not_asked(self):
        self.assertEqual(self.consent.needs_asking(manifest(permissions="")), ())

    def test_once_answered_it_is_not_asked_again(self):
        m = manifest()
        self.consent.grant(m.id, m.version, m.permissions.names)
        self.assertEqual(self.consent.needs_asking(m), ())

    def test_an_update_asking_for_more_is_asked_about_the_more(self):
        """Consent to read files is not consent to reach the network."""
        first = manifest(permissions='files = ["show"]')
        self.consent.grant(first.id, first.version, first.permissions.names)

        second = manifest(permissions='files = ["show"]\nnetwork = ["*"]',
                          version="2.0.0")
        self.assertEqual(self.consent.needs_asking(second), ("network",))

    def test_native_is_not_a_question_for_the_user(self):
        m = parse(PLUGIN.format(version="1.0.0", permissions="native = true"),
                  bundled=True)
        self.assertEqual(self.consent.needs_asking(m), ())


class TestRemembering(ConsentTestCase):
    def test_it_survives_a_restart(self):
        m = manifest()
        self.consent.grant(m.id, m.version, ["files"])
        self.assertEqual(Consent(self.consent.path).allowed("rss_import"),
                         {"files"})

    def test_granting_less_than_was_asked_is_allowed(self):
        m = manifest()
        self.consent.grant(m.id, m.version, ["files"])
        self.assertEqual(self.consent.allowed(m.id), {"files"})

    def test_a_capability_can_be_taken_back(self):
        m = manifest()
        self.consent.grant(m.id, m.version, m.permissions.names)
        self.consent.revoke(m.id, "network")
        self.assertEqual(self.consent.allowed(m.id), {"files"})

    def test_forgetting_a_plugin_asks_again_next_time(self):
        m = manifest()
        self.consent.grant(m.id, m.version, m.permissions.names)
        self.consent.forget(m.id)
        self.assertEqual(set(self.consent.needs_asking(m)), {"files", "network"})

    def test_a_damaged_file_does_not_grant_anything(self):
        with open(self.consent.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertEqual(Consent(self.consent.path).allowed("rss_import"), set())


if __name__ == "__main__":
    unittest.main()
