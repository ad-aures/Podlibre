"""
Put the roadmap on Codeberg as milestones and issues.

The page in `docs/` explains the plan; this makes it something people can
follow, claim and close. One milestone per project milestone, one issue per
line item, so the progress bar on the milestones page is computed from what is
actually done rather than from anyone remembering to edit a document.

Needs a Codeberg access token with `write:issue` and `write:repository`, in
CODEBERG_TOKEN. Create one at Settings -> Applications -> Access Tokens.

    CODEBERG_TOKEN=... env/bin/python tools/make-roadmap-issues.py --dry-run
    CODEBERG_TOKEN=... env/bin/python tools/make-roadmap-issues.py

Running it twice does not duplicate anything: a milestone or issue whose title
already exists is left exactly as it is, including whether it is closed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://codeberg.org/api/v1"
REPO = "adaures/Podlibre"

#: ``(milestone, description, [(line item, what it means)])``. The wording is
#: the roadmap page's; no figures appear here, deliberately.
PLAN = [
    ("Milestone 1 — Core System",
     "The backbone: a show file, a workflow, a plugin architecture with "
     "permissions, six languages, and a binary for each platform.",
     [("Database", "Stores podcast and episode data, for easy backups and migrations"),
      ("Core system", "Workflows and plugin integration"),
      ("Plugin architecture", "Modular customisation for the various podcasting tasks"),
      ("Internationalisation", "Multiple languages, so it is usable worldwide"),
      ("Linux packaging", "Straightforward installation"),
      ("macOS packaging", "Straightforward installation"),
      ("Windows packaging", "Straightforward installation"),
      ("Documentation", "Written before the code, and kept true to it")]),
    ("Milestone 2 — Audio Filter Plugins",
     "Making a recording sound like a broadcast, each step a plugin of its own.",
     [("Plugin: audio noise reduction", "Reduces background noise for cleaner sound"),
      ("Plugin: audio compression", "Keeps the volume consistent"),
      ("Plugin: audio normalisation", "Balances levels for clarity"),
      ("Plugin: loudness normalisation", "Brings loudness to the broadcast standards"),
      ("Documentation", "")]),
    ("Milestone 3 — Transcription Plugins",
     "Transcription that runs on your own machine, and an editor worth using "
     "on what it produces.",
     [("Plugin: automatic transcription",
       "Text from audio, locally, with no third-party service"),
      ("Plugin: manual transcription correction",
       "An efficient interface for fixing what the machine got wrong"),
      ("Documentation", "")]),
    ("Milestone 4 — Audio Editing Plugins", "",
     [("Plugin: audio editing", "Cutting, rearranging and refining audio"),
      ("Plugin: music insertion", "Adding music tracks to an episode"),
      ("Documentation", "")]),
    ("Milestone 5 — Metadata Plugins", "",
     [("Plugin: chapter editing", "Chapters, for navigating an episode"),
      ("Plugin: metadata editing",
       "ID3 tags, RSS data and Podcasting 2.0 tags in one place"),
      ("Documentation", "")]),
    ("Milestone 6 — Export Plugins",
     "Getting the finished episode out, to a disk or to a host.",
     [("Plugin: export locally", "Save an episode to a drive"),
      ("Plugin: publish to Castopod", ""),
      ("Plugin: publish to Funkwhale", "Decentralised podcast hosting"),
      ("Plugin: publish to Faircamp", ""),
      ("Documentation", "")]),
]

#: Milestone 1 is finished, so its issues are opened and closed at once rather
#: than left looking like outstanding work.
DONE = {"Milestone 1 — Core System"}


def call(token: str, method: str, path: str, body=None):
    request = urllib.request.Request(
        f"{API}/repos/{REPO}/{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"token {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.loads(answer.read() or "null")
    except urllib.error.HTTPError as problem:
        raise SystemExit(
            f"{method} {path} -> {problem.code} {problem.read().decode()[:300]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be created, and create nothing")
    options = parser.parse_args()

    token = os.environ.get("CODEBERG_TOKEN", "")
    if not token and not options.dry_run:
        raise SystemExit("CODEBERG_TOKEN is not set")

    existing_milestones, existing_issues = {}, set()
    if not options.dry_run:
        for state in ("open", "closed"):
            for milestone in call(token, "GET", f"milestones?state={state}") or []:
                existing_milestones[milestone["title"]] = milestone["id"]
            for issue in call(token, "GET",
                              f"issues?state={state}&type=issues&limit=200") or []:
                existing_issues.add(issue["title"])

    made = skipped = 0
    for title, description, lines in PLAN:
        if title in existing_milestones:
            milestone_id = existing_milestones[title]
            print(f"  = {title}")
        elif options.dry_run:
            milestone_id = None
            print(f"  + {title}")
        else:
            milestone_id = call(token, "POST", "milestones",
                                {"title": title, "description": description})["id"]
            print(f"  + {title}")

        for line, means in lines:
            name = f"{title.split('—')[0].strip()}: {line}"
            if name in existing_issues:
                skipped += 1
                continue
            made += 1
            if options.dry_run:
                print(f"      + {name}")
                continue
            issue = call(token, "POST", "issues", {
                "title": name,
                "body": (f"{means}\n\n" if means else "")
                        + "Part of the funded roadmap. See "
                          "https://docs.podlibre.org/project/roadmap/",
                "milestone": milestone_id})
            if title in DONE:
                call(token, "PATCH", f"issues/{issue['number']}",
                     {"state": "closed"})

    print(f"\n  {made} issues to create, {skipped} already there")
    if options.dry_run:
        print("  nothing was created; drop --dry-run to do it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
