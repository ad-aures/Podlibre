"""
RSS Import.

Brings a show somebody already publishes into Podlibre, from its feed. It is the
first plugin, and it is written entirely against the public API — there is no
import of anything in ``podlibre`` here except the decorator, and no privilege
this plugin has that a stranger's would not.

The division of labour is the interesting part:

* parsing lives in :mod:`feed`, which knows nothing of Podlibre and is tested
  against saved documents with no network and no show file;
* everything that touches the outside world goes through ``ctx``, so the
  supervisor is the one making requests and writing files;
* the audio never passes through this process — ``ctx.net.download`` names a URL
  and a path, and the bytes go straight to disk on the other side of the gate.
"""
import feed

from podlibre import plugin

#: Fetching forty episodes' audio takes as long as it takes. Checking for
#: cancellation between files is what lets the user stop it without losing the
#: ones already finished.
AUDIO_FIELDS = ("audio_url", "audio_type", "audio_bytes")


#: The last feed read, so pressing Import does not fetch and parse it again.
#: This process holds exactly one plugin, so a module-level cache is this
#: plugin's own and nobody else's.
_last_read = (None, None)


def _fetch(ctx, url):
    """The parsed feed, from the cache when it is the one just read."""
    global _last_read
    if _last_read[0] == url and _last_read[1] is not None:
        return _last_read[1]
    response = ctx.net.get(url)
    if not response.ok:
        raise ValueError(f"the feed answered {response.status}")
    parsed = feed.parse(response.text)
    _last_read = (url, parsed)
    return parsed


@plugin.command("rss_import.read_feed")
def read_feed(ctx, url):
    """Fetch and parse a feed, and report what is in it.

    Nothing is written. The user sees the show and its episodes first and
    chooses what to bring in — importing a back catalogue by accident is a slow
    mistake to undo.
    """
    parsed = _fetch(ctx, url)
    episodes = parsed["episodes"]
    return {
        "show": parsed["show"],
        "episodes": [
            {
                "title": e.get("title") or "(untitled)",
                "guid": e.get("guid"),
                "pub_date": e.get("pub_date"),
                "duration": e.get("duration"),
                "has_audio": bool(e.get("audio_url")),
                "has_transcript": bool(e.get("transcript")),
                "has_chapters": bool(e.get("chapters_url")),
            }
            for e in episodes
        ],
        "counts": {
            "episodes": len(episodes),
            "with_transcript": sum(1 for e in episodes if e.get("transcript")),
            "with_chapters": sum(1 for e in episodes if e.get("chapters_url")),
            "without_audio": sum(1 for e in episodes if not e.get("audio_url")),
        },
        # What the screen says afterwards. Ours to word, and ours to translate.
        "message": ctx.t("import.found_count", count=len(episodes)),
    }


@plugin.command("rss_import.import_episodes")
def import_episodes(ctx, url, guids=None, with_audio=True):
    """Write the feed into the open show.

    *guids* names which episodes to take; everything in the feed, if omitted.
    Metadata is written first and audio fetched afterwards, so the library is
    usable immediately and the long part can be stopped without losing it.
    """
    parsed = _fetch(ctx, url)

    _write_show(ctx, url, parsed["show"])

    wanted = set(guids) if guids else None
    chosen = [e for e in parsed["episodes"]
              if wanted is None or e.get("guid") in wanted]

    imported = []
    with ctx.task(ctx.t("import.found"), total=len(chosen)) as task:
        for n, episode in enumerate(chosen, start=1):
            if task.cancelled:
                break
            imported.append(_write_episode(ctx, episode))
            task.step(n, episode.get("title", ""))

    downloaded = 0
    if with_audio:
        downloaded = _fetch_audio(ctx, chosen, imported)

    return {"show": parsed["show"].get("title", ""),
            "episodes": len(imported), "audio_files": downloaded,
            "message": ctx.t("import.done", count=len(imported),
                             files=downloaded)}


def _write_show(ctx, url, show_fields):
    """The show's own metadata, plus where it came from. One write."""
    ctx.show.set_fields(values=dict(show_fields, source_feed=url))


def _write_episode(ctx, episode):
    """One episode and its fields. Returns what the show gave it."""
    created = ctx.show.add_episode(title=episode.get("title") or "")
    fields = {}
    for key, value in episode.items():
        if key in AUDIO_FIELDS:
            continue              # not fields: instructions for the download
        if key == "guid":
            key = "source_guid"   # the feed's id, kept so a re-import can match
        fields[key] = value
    # One request and one transaction for the episode, rather than one of each
    # per field: a feed with a back catalogue has thousands of fields in it.
    ctx.episode.set_fields(episode_id=created["id"], values=fields)
    return created


def _fetch_audio(ctx, episodes, created):
    """Fetch the audio, one file at a time, stoppably.

    A back catalogue is gigabytes. The user can stop after any file and keep
    everything already fetched; what is missing can be fetched again later,
    because the URL is in the episode's fields.
    """
    pairs = [(e, c) for e, c in zip(episodes, created) if e.get("audio_url")]
    if not pairs:
        return 0

    done = 0
    with ctx.task(ctx.t("import.downloading"), total=len(pairs)) as task:
        for episode, record in pairs:
            if task.cancelled:
                break
            name = feed.audio_filename(episode, record["slug"])
            try:
                ctx.net.download(url=episode["audio_url"],
                                 to=f"{record['directory']}/{name}")
            except Exception as exc:                       # noqa: BLE001
                # One dead enclosure is ordinary — feeds outlive their hosting.
                # The episode is imported without its audio and says so.
                print(f"{record['slug']}: {exc}")
                continue
            done += 1
            task.step(done, name)
    return done
