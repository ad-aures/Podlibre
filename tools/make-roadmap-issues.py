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
import time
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
     [("Milestone 1: Database",
       "Stores podcast and episode data, for easy backups and migrations"),
      ("Milestone 1: Core system", "Workflows and plugin integration"),
      ("Milestone 1: Plugin architecture",
       "Modular customisation for the various podcasting tasks"),
      ("Milestone 1: Internationalisation",
       "Multiple languages, so it is usable worldwide"),
      ("Milestone 1: Linux packaging", "Straightforward installation"),
      ("Milestone 1: macOS packaging", "Straightforward installation"),
      ("Milestone 1: Windows packaging", "Straightforward installation"),
      ("Milestone 1: Documentation",
       "Written before the code, and kept true to it")]),
    ("Milestone 2 — Audio Filter Plugins",
     "Making a recording sound like a broadcast, each step a plugin of its own.",
     [("Reduce background noise", "Cleaner sound from an imperfect room"),
      ("Keep the volume consistent", "Compression, so nothing is lost or startling"),
      ("Balance the levels for clarity", "Normalisation across an episode"),
      ("Meet the broadcast loudness standards",
       "Loudness normalisation, so a podcast sits where listeners expect"),
      ("Write up the audio filters", "Documentation for this milestone")]),
    ("Milestone 3 — Transcription Plugins",
     "Transcription that runs on your own machine, and an editor worth using "
     "on what it produces.",
     [("Transcribe an episode on this machine",
       "Text from audio, locally, with no third-party service"),
      ("Correct a transcript by hand",
       "An efficient interface for fixing what the machine got wrong"),
      ("Write up transcription", "Documentation for this milestone")]),
    ("Milestone 4 — Audio Editing Plugins", "",
     [("Cut and rearrange audio", "Editing an episode into its final shape"),
      ("Add music to an episode", "Inserting tracks alongside the voice"),
      ("Write up the editor", "Documentation for this milestone")]),
    ("Milestone 5 — Metadata Plugins", "",
     [("Add and manage chapters", "So a listener can navigate an episode"),
      ("Edit tags and feed data",
       "ID3, RSS and Podcasting 2.0 tags in one place"),
      ("Write up metadata", "Documentation for this milestone")]),
    ("Milestone 6 — Export Plugins",
     "Getting the finished episode out, to a disk or to a host.",
     [("Save a finished episode to disk", "Export locally"),
      ("Publish to Castopod", "Hosting by the people behind Podlibre"),
      ("Publish to Funkwhale", "Decentralised podcast hosting"),
      ("Publish to Faircamp", "Static, self-hosted publishing"),
      ("Write up publishing", "Documentation for this milestone")]),
]

#: Milestone 1 is finished, so its issues are opened and closed at once rather
#: than left looking like outstanding work.
DONE = {"Milestone 1 — Core System"}


#: Codeberg refuses issues it considers similarly *named*. Waiting does not
#: help -- the next title is still similar to the ones already posted -- so
#: this retries briefly in case the limit really is about pace, then stops and
#: says what is actually wrong.
PATIENCE = (30,)


def call(token: str, method: str, path: str, body=None, patient: bool = True):
    for wait in PATIENCE + (None,):
        request = urllib.request.Request(
            f"{API}/repos/{REPO}/{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"token {token}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return json.loads(answer.read() or "null")
        except urllib.error.HTTPError as problem:
            said = problem.read().decode()[:300]
            if problem.code == 429 and patient and wait is not None:
                print(f"      refused; trying once more in {wait}s")
                time.sleep(wait)
                continue
            if problem.code == 429:
                raise SystemExit(
                    f"{method} {path} -> 429 {said}\n\n"
                    "Codeberg refuses issues whose titles resemble ones just "
                    "posted. Waiting will not clear it: give the remaining "
                    "lines titles that differ from each other, or create them "
                    "in the web interface.")
            raise SystemExit(f"{method} {path} -> {problem.code} {said}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be created, and create nothing")
    parser.add_argument("--delay", type=float, default=20.0,
                        help="seconds between issues (default 20)")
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

    delay = options.delay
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
            # The line is the title. Prefixing every one with its milestone
            # made twenty-seven issues that read alike, and Codeberg refuses
            # similarly named issues as spam -- rightly, since that is what a
            # run of near-identical titles from one account looks like.
            name = line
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
            # Gentle on purpose. The whole plan is twenty-seven issues posted
            # by one account in one minute, which is what spam looks like.
            time.sleep(delay)

    print(f"\n  {made} issues to create, {skipped} already there")
    if options.dry_run:
        print("  nothing was created; drop --dry-run to do it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
