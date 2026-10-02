"""
What the user has allowed each plugin.

A manifest asks; this remembers the answer; the capability gate enforces it. The
three are deliberately separate — a plugin that asks for the network and is
refused still installs and still works as far as it can, which is why the answer
cannot live in the manifest.

Answers are remembered per plugin and per capability, with the *version* that
asked. A plugin that updates and asks for something new is asked about again:
consenting to a plugin reading your files last March is not consent for it to
start reaching the network this week.

No Qt: the path is passed in, so the application decides where it lives and the
tests put it in a temporary folder.
"""
from __future__ import annotations

from . import jsonstore

VERSION = 1


class Consent:
    """What was granted, remembered across restarts."""

    def __init__(self, path: str):
        self.path = path
        self._granted: dict[str, dict] = {}
        self.load()

    # -- the file ----------------------------------------------------------
    def load(self) -> None:
        raw = jsonstore.read(self.path)
        self._granted = {
            plugin: {"version": entry.get("version", ""),
                     "allowed": list(entry.get("allowed", []))}
            for plugin, entry in (raw.get("plugins") or {}).items()
            if isinstance(entry, dict)}

    def save(self) -> None:
        jsonstore.write(self.path, {"version": VERSION, "plugins": self._granted})

    # -- asking and answering ---------------------------------------------
    def allowed(self, plugin: str) -> set[str]:
        return set(self._granted.get(plugin, {}).get("allowed", []))

    def grant(self, plugin: str, version: str, capabilities) -> None:
        self._granted[plugin] = {"version": version,
                                 "allowed": sorted(set(capabilities))}
        self.save()

    def revoke(self, plugin: str, capability: str) -> None:
        entry = self._granted.get(plugin)
        if not entry:
            return
        entry["allowed"] = [c for c in entry["allowed"] if c != capability]
        self.save()

    def forget(self, plugin: str) -> None:
        self._granted.pop(plugin, None)
        self.save()

    def needs_asking(self, manifest) -> tuple[str, ...]:
        """Capabilities this manifest wants that have not been answered.

        Everything, when the plugin is new. Only the new ones when it has been
        updated — being asked again about what you already allowed is how people
        learn to click through dialogs without reading them.
        """
        from .capabilities import needs_consent
        asked = [c for c in manifest.permissions.names if needs_consent(c)]
        if not asked:
            return ()
        entry = self._granted.get(manifest.id)
        if entry is None:
            return tuple(asked)
        # Only what has not been answered, whether or not the plugin has been
        # updated since: being asked again about what you already allowed is how
        # people learn to click through dialogs without reading them. The stored
        # version is kept as a record of what was agreed to, not as a test.
        already = set(entry.get("allowed", []))
        return tuple(c for c in asked if c not in already)

    def all(self) -> dict[str, dict]:
        return {k: dict(v) for k, v in self._granted.items()}
