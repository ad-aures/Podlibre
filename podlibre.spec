# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller build for Podlibre.
#
#     pip install -r requirements-build.txt
#     pyinstaller podlibre.spec
#
# Three things about this application shape the spec.
#
# 1. **Plugins are loaded by scanning a directory**, not by importing them, so
#    PyInstaller's static analysis never sees them. Each plugin ships as *data*
#    and each of its modules is named as a hidden import; anything a plugin
#    imports which the rest of Podlibre does not must be named too, or the
#    plugin fails to load in the packaged build only — the worst kind of bug,
#    because it cannot happen on the machine that built it.
#
# 2. **Nothing writable is beside the executable.** The library of shows lives
#    under the per-user application data directory, and a show lives wherever
#    the user put it. This is worth stating because the obvious
#    mistake — keeping state next to the application — is invisible when running
#    from source and silently destroys a user's work in a one-file build, where
#    "next to the application" is a temporary directory deleted on exit.
#
# 3. **Themes and translations are data**, read from disk at startup. Without
#    them the application starts with no stylesheet and every string showing as
#    its key.
import os
import sys

block_cipher = None
project_root = os.path.abspath(os.path.dirname(SPEC))
plugins_root = os.path.join(project_root, 'plugins')


def plugin_modules():
    """Every plugin module, as a hidden import.

    A plugin is a directory of modules, imported by the loader by name at
    runtime rather than by an import statement PyInstaller could follow.
    """
    modules = []
    if not os.path.isdir(plugins_root):
        return modules
    for entry in sorted(os.listdir(plugins_root)):
        directory = os.path.join(plugins_root, entry)
        if not os.path.isdir(directory) or entry.startswith('__'):
            continue
        for filename in sorted(os.listdir(directory)):
            if filename.endswith('.py') and not filename.startswith('__'):
                modules.append(f'{entry}.{filename[:-3]}')
    return modules


def present(*relative):
    """Bundle a path only if it exists, so an absent optional asset is not a
    build failure.

    PyInstaller's (source, destination) names the destination *directory*. For
    a folder that is the folder itself; for a single file it is the folder to
    drop it in, and naming the file there produces a directory of that name
    with the file inside it -- which fails at runtime, not at build time.
    """
    path = os.path.join(project_root, *relative)
    if not os.path.exists(path):
        return []
    inside = os.path.join(*relative)
    destination = inside if os.path.isdir(path) else (os.path.dirname(inside) or '.')
    return [(path, destination)]


hiddenimports = [
    # Imported by the loader by name, so nothing imports them in a way
    # PyInstaller can follow.
] + plugin_modules()

datas = []
datas += present('plugins')      # the plugins themselves, read as files
datas += present('locales')      # six catalogues, read as .po at startup
datas += present('themes')       # fourteen colours each, read at startup
datas += present('fonts')        # PodcastFont: every workflow step's glyph,
                                 # and the licence that must travel with it
datas += present('podlibre.svg')  # the window and taskbar icon, drawn at any size
datas += present('ondine.svg')   # the logo, drawn by the welcome and About screens
datas += present('bw-ico.svg')   # the same squid as one shape, drawn wherever
                                 # Podlibre's own mark goes as an icon
datas += present('notice.json')  # what the project says about this build,
                                 # until the repository is reached for a newer one

a = Analysis(
    # `launcher.py`, not `podlibre/__main__.py`: PyInstaller runs its entry
    # script as a top-level module with no parent package, and __main__.py
    # imports its own package relatively. Using it directly builds a binary
    # that dies on the first import, and nothing running from source notices.
    ['launcher.py'],
    pathex=[project_root, plugins_root],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Qt ships a great deal Podlibre does not use. Leaving them out keeps
        # the binary to something a podcaster will actually download.
        #
        # Only what nothing imports: QtMultimedia was in this list from when
        # the player did its own playback, and every build after the player
        # moved to QMediaPlayer died on `import PySide6.QtMultimedia` at the
        # first screen. `tests/test_packaging.py` holds the list to that now.
        'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
        'PySide6.Qt3DCore', 'PySide6.QtCharts', 'PySide6.QtDataVisualization',
        'PySide6.QtQuick', 'PySide6.QtQml',
        'tkinter',
    ],
    noarchive=False,
)

# Bundling a plugin folder takes everything in it, which on a machine that has
# run the tests includes __pycache__. Compiled copies of modules the bundle
# already carries are dead weight, and shipping somebody's build artefacts is
# untidy at best.
a.datas = [entry for entry in a.datas if '__pycache__' not in entry[0]]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)


def icon_for_this_platform():
    """Windows wants .ico, macOS wants .icns, Linux ignores it.

    Passing a .png on Windows or macOS is not an error at build time and
    produces an application with no icon, which is why this is explicit.
    """
    import sys
    wanted = {'win32': 'favicon.ico', 'darwin': 'podlibre.icns'}.get(sys.platform)
    if wanted is None:
        return None
    path = os.path.join(project_root, wanted)
    return path if os.path.exists(path) else None


def windows_properties():
    """What Windows shows under Properties, and what a code signing service
    checks before it signs: the product's name, and one version everywhere."""
    if sys.platform != 'win32':
        return None
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable,
        VarFileInfo, VarStruct, VSVersionInfo)
    sys.path.insert(0, project_root)
    from podlibre import __version__
    numbers = tuple(int(part) for part in __version__.split('.')) + (0,)
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            # 0409 and 04B0: American English, Unicode.
            StringFileInfo([StringTable('040904B0', [
                StringStruct('CompanyName', 'ad aures'),
                StringStruct('FileDescription', 'Podlibre'),
                StringStruct('FileVersion', __version__),
                StringStruct('InternalName', 'podlibre'),
                StringStruct('OriginalFilename', 'podlibre.exe'),
                StringStruct('ProductName', 'Podlibre'),
                StringStruct('ProductVersion', __version__),
            ])]),
            VarFileInfo([VarStruct('Translation', [0x0409, 0x04B0])]),
        ])


executable = dict(
    name='podlibre',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    # The window is the application; a console behind it on Windows and macOS
    # is noise. Diagnostics go to the Tasks screen and the log, not a terminal.
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_for_this_platform(),
    version=windows_properties(),
)

if sys.platform == 'darwin':
    # A folder inside a .app rather than one file, for three reasons found on
    # a Mac. Finder and the Dock take the icon from the bundle, never from a
    # bare executable. A bare executable opens a Terminal window when double-
    # clicked. And a one-file build unpacks itself afresh at every launch, which
    # macOS answers by checking every library again: about 14 s each time, for
    # the window and for every plugin, against half a second from a folder
    # once the first launch has been checked.
    sys.path.insert(0, project_root)
    from podlibre import __version__

    # Built for the kind of Mac that builds it. One bundle for Intel and
    # Apple Silicon would need every library to carry both, and numpy and
    # pedalboard are published for one or the other.

    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **executable)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False,
                   name='podlibre')
    app = BUNDLE(
        coll,
        name='Podlibre.app',
        icon=icon_for_this_platform(),
        # Fixed for good once released: macOS keys a user's permissions and
        # settings to it. See "Application identifier" in the README.
        bundle_identifier='org.podlibre.podlibre',
        version=__version__,
        info_plist={'NSHighResolutionCapable': True},
    )
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
              **executable)
