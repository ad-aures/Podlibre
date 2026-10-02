"""
Create a show with a few episodes, to have something to open.

    env/bin/python tools/make-demo-show.py ~/Podlibre-Demo

Nothing in Podlibre needs this; it exists so the workflow screen has an episode
on it the first time you look, instead of an empty window.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podlibre import fields as F                                # noqa: E402
from podlibre.show import Show                                  # noqa: E402

EPISODES = [
    ("Le son du silence", "What a room sounds like when nobody speaks."),
    ("Micros de poche", "Recording a city with what fits in a pocket."),
    ("Ondes courtes", "The people still listening on shortwave."),
]


def main() -> int:
    where = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1
                               else "~/Podlibre-Demo")
    if os.path.exists(where):
        print(f"{where} already exists; pick another path or delete it")
        return 1

    show = Show.create(where, "Ondes Courtes")
    show.set_show_field("author", "Camille Roux")
    show.set_show_field("description", "L'émission qui écoute le silence.")
    for title, summary in EPISODES:
        episode = show.add_episode(title)
        show.set_fields(F.EPISODE, episode.id, {"summary": summary})
    show.close()

    print(f"  {where}")
    print(f"  {len(EPISODES)} episodes. Open it with:")
    print(f"      env/bin/python -m podlibre '{where}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
