"""
Podlibre — an open-source desktop app for making podcasts.

Every part of Podlibre is a plugin, and the plugins it ships use the same public
API anyone else can use. See ``docs/architecture/overview.md`` for what runs
where, and ``docs/plugins/writing-a-plugin.md`` for how to add to it.

This package holds the model and the engines. Nothing here imports a widget
toolkit: the window is a separate layer that reads this one.
"""

__version__ = "0.1.0.dev0"
