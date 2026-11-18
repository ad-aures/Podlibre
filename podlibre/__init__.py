"""
Podlibre — an open-source desktop app for making podcasts.

Every part of Podlibre is a plugin, and the plugins it ships use the same public
API anyone else can use. See ``docs/architecture/overview.md`` for what runs
where, and ``docs/plugins/writing-a-plugin.md`` for how to add to it.

This package holds the model and the engines, which import no widget toolkit.
The window is ``podlibre.ui``, and ``__main__`` is where the two are introduced
to each other. ``plugin`` and ``notice`` are the two modules here that reach
Qt: a plugin's page is made of widgets, and the notice answers on a signal.
"""

__version__ = "0.1.0"
