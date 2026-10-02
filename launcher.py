"""
Entry point for the packaged build.

PyInstaller runs its entry script as a top-level module named ``__main__``, with
no parent package. ``podlibre/__main__.py`` cannot be used for that: it imports
its own package relatively, which is correct for ``python -m podlibre`` and
fails immediately as a plain script. The failure is only visible in a built
binary, which is the worst place to find out, so this file exists to be the
script and the package is imported properly here.

Running from source is unchanged:

    python -m podlibre
"""
import os
import sys

# A frozen one-file build unpacks beside this script; from source, the project
# root is this file's directory. Either way the package is importable from here.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from podlibre.__main__ import main      # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
