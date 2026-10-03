"""Tests for :mod:`podlibre.capabilities` — the gate.

The confinement tests are the ones worth reading. They are not proof against a
hostile plugin, which is not a thing this architecture claims, but they are the
difference between a plugin that cannot wander out of its folder by accident and
one that can.

    python -m unittest discover -s tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import capabilities as C                       # noqa: E402
from podlibre.manifest import parse                          # noqa: E402
from podlibre.show import Show                               # noqa: E402

PLUGIN = """
[plugin]
id = "rss_import"
name = "RSS Import"
version = "1.0.0"
api = "1"
"""


def manifest(permissions: str = ""):
    return parse(PLUGIN + permissions)


class Recorder:
    """A transport that records instead of reaching the network."""

    def __init__(self):
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(("get", url, kw))
        return f"body of {url}"

    def post(self, url, **kw):
        self.calls.append(("post", url, kw))
        return f"posted to {url}"


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podlibre-gate-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("Pilot")
        self.recorder = Recorder()
        self.gate = C.default_gate(transport=self.recorder)

    def context(self, permissions: str = "", *, granted=True, episode=False):
        m = manifest(permissions)
        grant = (C.Grant.everything_asked(m) if granted else C.Grant.nothing(m))
        return self.gate.context_for(
            m, grant, show=self.show,
            episode_id=self.episode.id if episode else None)


class TestWhatIsNotAskedFor(GateTestCase):
    def test_a_context_with_no_permissions_has_no_capabilities(self):
        ctx = self.context()
        for attribute in ("files", "net", "llm", "transcribe", "audio"):
            self.assertFalse(hasattr(ctx, attribute), attribute)

    def test_the_error_tells_the_author_what_to_write(self):
        ctx = self.context()
        with self.assertRaises(AttributeError) as caught:
            ctx.net
        message = str(caught.exception)
        self.assertIn("plugin.toml", message)
        self.assertIn("network", message)

    def test_asked_for_but_refused_reads_differently_from_never_asked(self):
        ctx = self.context('[permissions]\nnetwork = ["*"]', granted=False)
        with self.assertRaises(AttributeError) as caught:
            ctx.net
        self.assertIn("has not granted", str(caught.exception))

    def test_what_needs_no_permission_is_always_there(self):
        ctx = self.context()
        self.assertIs(ctx.show, self.show)
        self.assertEqual(ctx.t("some.key"), "some.key")

    def test_revoking_later_takes_the_capability_away(self):
        m = manifest('[permissions]\nnetwork = ["*"]')
        grant = C.Grant.everything_asked(m).without(C.NETWORK)
        ctx = self.gate.context_for(m, grant, show=self.show)
        self.assertFalse(hasattr(ctx, "net"))


def _can_symlink() -> bool:
    """Whether this machine lets an ordinary user make one.

    Windows reserves it for administrators unless developer mode is on, and the
    confinement being tested is the same either way -- so the test is skipped
    rather than the suite being red on a platform that simply says no.
    """
    import shutil
    import tempfile

    folder = tempfile.mkdtemp()
    try:
        os.symlink(folder, os.path.join(folder, "probe"))
        return True
    except (OSError, NotImplementedError, AttributeError):
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class TestFiles(GateTestCase):
    def setUp(self):
        super().setUp()
        self.ctx = self.context('[permissions]\nfiles = ["show"]')

    def test_it_reads_and_writes_inside_its_folder(self):
        self.ctx.files.write_text("notes.txt", "hello")
        self.assertEqual(self.ctx.files.read_text("notes.txt"), "hello")
        self.assertIn("notes.txt", self.ctx.files.listdir())

    def test_it_makes_the_folders_it_needs(self):
        self.ctx.files.write_text("a/b/c.txt", "deep")
        self.assertEqual(self.ctx.files.read_text("a/b/c.txt"), "deep")

    def test_dot_dot_does_not_get_out(self):
        with self.assertRaises(C.Denied) as caught:
            self.ctx.files.read_text("../../../etc/passwd")
        self.assertIn("outside the folder", str(caught.exception))

    def test_an_absolute_path_is_refused_not_reinterpreted(self):
        # Absolute on the platform running the test: "/etc/passwd" is a
        # relative-ish oddity on Windows, so it exercised the wrong branch.
        absolute = os.path.join(os.path.abspath(os.sep), "etc", "passwd")
        with self.assertRaises(C.Denied) as caught:
            self.ctx.files.read_text(absolute)
        self.assertIn("absolute", str(caught.exception))

    @unittest.skipUnless(_can_symlink(),
                         "making a symlink needs administrator rights here")
    def test_a_symlink_planted_inside_does_not_get_out(self):
        """Confinement is checked on the resolved path, which is the point."""
        outside = os.path.join(self.tmp, "secret.txt")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("not yours")
        os.symlink(outside, os.path.join(self.show.directory, "link.txt"))
        with self.assertRaises(C.Denied):
            self.ctx.files.read_text("link.txt")

    def test_exists_says_no_rather_than_raising_for_a_path_outside(self):
        self.assertFalse(self.ctx.files.exists("../elsewhere"))

    def test_narrowing_to_an_episode_narrows_the_root(self):
        ctx = self.context('[permissions]\nfiles = ["episode"]', episode=True)
        ctx.files.write_text("camille.wav", "")
        self.assertTrue(os.path.isfile(os.path.join(
            self.show.directory, self.episode.directory, "camille.wav")))
        with self.assertRaises(C.Denied):
            ctx.files.read_text("../../Show.podlibre")


class TestNetwork(GateTestCase):
    def test_it_calls_a_host_that_was_declared(self):
        ctx = self.context('[permissions]\nnetwork = ["ondescourtes.fr"]')
        ctx.net.get("https://ondescourtes.fr/feed.xml")
        self.assertEqual(self.recorder.calls[0][1],
                         "https://ondescourtes.fr/feed.xml")

    def test_a_host_that_was_not_declared_is_refused(self):
        ctx = self.context('[permissions]\nnetwork = ["ondescourtes.fr"]')
        with self.assertRaises(C.Denied) as caught:
            ctx.net.get("https://example.com/")
        self.assertIn("ondescourtes.fr", str(caught.exception))
        self.assertEqual(self.recorder.calls, [])

    def test_a_wildcard_means_anywhere(self):
        ctx = self.context('[permissions]\nnetwork = ["*"]')
        ctx.net.get("https://anything.example/")
        self.assertEqual(len(self.recorder.calls), 1)

    def test_a_subdomain_pattern_works(self):
        ctx = self.context('[permissions]\nnetwork = ["*.castopod.org"]')
        ctx.net.get("https://api.castopod.org/v1")
        with self.assertRaises(C.Denied):
            ctx.net.get("https://castopod.org.evil.example/")

    def test_only_http_and_https(self):
        ctx = self.context('[permissions]\nnetwork = ["*"]')
        for url in ("file:///etc/passwd", "ftp://example.com/x"):
            with self.subTest(url), self.assertRaises(C.Denied):
                ctx.net.get(url)

    def test_a_timeout_is_always_set(self):
        """A plugin that forgets one would otherwise wedge its own process."""
        ctx = self.context('[permissions]\nnetwork = ["*"]')
        ctx.net.get("https://example.com/")
        self.assertIn("timeout", self.recorder.calls[0][2])


class TestWhatThisBuildProvides(GateTestCase):
    def test_a_capability_nobody_supplies_is_refused_at_install(self):
        m = manifest("[permissions]\ntranscription = true")
        with self.assertRaises(C.NotProvided) as caught:
            self.gate.check_installable(m)
        self.assertIn("transcription", str(caught.exception))

    def test_what_is_supplied_installs_cleanly(self):
        m = manifest('[permissions]\nfiles = ["show"]\nnetwork = ["*"]')
        self.gate.check_installable(m)       # does not raise
        self.assertEqual(self.gate.unsupported(m), ())

    def test_native_is_not_a_provider_question(self):
        """It is settled by the manifest being bundled, not by the gate."""
        m = parse(PLUGIN + "[permissions]\nnative = true", bundled=True)
        self.assertEqual(self.gate.unsupported(m), ())


class TestGrants(unittest.TestCase):
    def test_a_grant_never_exceeds_what_was_asked(self):
        m = manifest('[permissions]\nfiles = ["show"]')
        grant = C.Grant.everything_asked(m)
        self.assertEqual(grant.allowed, {"files"})
        self.assertFalse(grant.has(C.NETWORK))

    def test_refusing_everything_still_loads_the_plugin(self):
        m = manifest('[permissions]\nnetwork = ["*"]')
        grant = C.Grant.nothing(m)
        self.assertEqual(grant.allowed, frozenset())
        self.assertEqual(grant.asked.network, ("*",))


if __name__ == "__main__":
    unittest.main()


class TestWhatThisBuildClaims(unittest.TestCase):
    """What the gate provides is a documented fact, so it is checked.

    `docs/project/milestone-1.md` says transcription and models have no
    implementation and a plugin asking for one is refused at install. The day
    somebody adds a provider, this fails and the sentence gets updated with it.
    """

    def test_exactly_two_capabilities_are_provided(self):
        self.assertEqual(set(C.default_gate().providers), {C.FILES, C.NETWORK})

    def test_the_rest_are_refused_by_name(self):
        for capability in (C.TRANSCRIPTION, C.AUDIO, C.LLM_LOCAL, C.LLM_REMOTE):
            with self.subTest(capability):
                self.assertNotIn(capability, C.default_gate().providers)
