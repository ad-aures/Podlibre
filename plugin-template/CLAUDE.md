# Working in this repository

This is a Podlibre plugin. Read `AGENT.md` first: it describes the hooks, the
loading rules and the house style, and most mistakes come from guessing at the
framework instead.

## Orientation

1. Read `AGENT.md`.
2. Read the plugin module. The class whose name ends with `Plugin` is the whole
   of the plugin's relationship with Podlibre.
3. Read `locales/en.po`. Every string a user sees belongs there.

## Rules

- The folder name is the plugin's id and must be a valid Python identifier.
- The class name must end with `Plugin`, or Podlibre will not find it.
- You share Podlibre's process: anything slow goes on a thread, and every long
  loop checks whether the user pressed Stop.
- You may import what Podlibre imports and nothing else. There is no
  per-plugin environment.
- You build your own widgets with PySide6, reusing Podlibre's objectNames.
- Comments explain why. No dead code, no bare `except`.
- Run the tests before claiming anything works, and report the real output.
