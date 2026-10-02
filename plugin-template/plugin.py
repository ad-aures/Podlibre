"""
My Plugin.

Rename this, and the id in plugin.toml, and you have your own.

You are running in a process of your own. You cannot freeze Podlibre's window,
you cannot reach anything you did not ask for in the manifest, and the user can
stop you at any moment. In exchange you never touch a widget: you describe a
screen in views/main.toml and Podlibre builds it.
"""
from podlibre import plugin


@plugin.command("my_plugin.save")
def save(ctx, note=""):
    """Store what the user typed.

    `ctx` is everything you are allowed to touch: the open show and episode, the
    capabilities your manifest asked for, a way to start a task, and your own
    translations. Ask for something you did not declare and you get an
    AttributeError that tells you which line of plugin.toml is missing.
    """
    ctx.episode.set_field(key="my_note", value=note.strip())
    # A `message` key is written under the screen as the status line. Word it
    # from your own catalogue: Podlibre will not invent a sentence for you,
    # because it has neither your meaning nor your translations.
    return {"note": ctx.episode.field(key="my_note"),
            "message": ctx.t("saved")}


@plugin.command("my_plugin.note_every_episode")
def note_every_episode(ctx, note=""):
    """The same, for every episode — and an example of taking your time.

    Anything that might take longer than a moment is a task: it shows up in
    Podlibre's Tasks screen with a Stop button, and `t.cancelled` is how you
    notice the user pressing it. Never loop without checking it.
    """
    episodes = ctx.show.episodes()
    with ctx.task(ctx.t("task.noting"), total=len(episodes)) as t:
        for n, episode in enumerate(episodes, start=1):
            if t.cancelled:
                return {"stopped_after": n - 1,
                        "message": ctx.t("stopped", count=n - 1)}
            ctx.episode.set_field(episode_id=episode["id"], key="my_note",
                                  value=note)
            t.step(n, episode["title"])
    return {"noted": len(episodes),
            "message": ctx.t("noted", count=len(episodes))}


# Writing more than one field? Send them together. Each set_field is a request
# to Podlibre and a transaction in the show file, so a dozen fields written one
# at a time is a dozen of each:
#
#     ctx.episode.set_fields(episode_id=episode["id"], values={
#         "my_note": note,
#         "my_rating": rating,
#     })
#
# One round trip, one transaction, and either all of them land or none do.
