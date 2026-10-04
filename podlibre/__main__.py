"""
Starting Podlibre.

    python -m podlibre

Builds the window, applies a theme, registers the commands the shell itself
provides, and opens whatever was open last. Plugins are started by the
supervisor, in their own processes, and nothing they do happens here.
"""
from __future__ import annotations

import os
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import workflow as W
from . import fields as F
from . import i18n, paths
from .commands import Registry
from .capabilities import Grant
from .consent import Consent
from .library import Library
from .supervisor import HOST_FLAG
from .tasks import TaskRegistry
from .manifest import load as load_manifest
from .show import Show
from .ui import theme as theming
from .ui.runner import PluginRunner
from .ui.screens import capability_words
from .ui.views import load as load_view
from .ui.window import MainWindow

ORGANISATION = "Ad Aures"
APPLICATION = "Podlibre"


def _use_interface_font(app) -> None:
    """Cantarell if the machine has it, else the best thing it does have.

    Qt's default is whatever "Sans Serif" resolves to, which is usually a face
    chosen for documents rather than interfaces and makes the whole application
    look unconsidered.
    """
    from PySide6.QtGui import QFont, QFontDatabase
    families = set(QFontDatabase.families())
    for name in theming.FONT_NAMES:
        if name in families:
            font = QFont(name)
            font.setPointSizeF(10.0)
            app.setFont(font)
            return


def state_dir() -> str:
    """Where Podlibre keeps what is its own rather than a show's.

    The library of show folders, and the preferences. Shows themselves live
    wherever the user put them; nothing of theirs is here.

    PODLIBRE_STATE_DIR puts it elsewhere, so that checking a built binary does
    not write into the library of whoever runs the check. On macOS nothing else
    can: Qt asks the system for this directory and ignores HOME.
    """
    root = os.environ.get("PODLIBRE_STATE_DIR")
    if not root:
        from PySide6.QtCore import QStandardPaths
        root = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation)
        root = root or os.path.join(os.path.expanduser("~"), ".podlibre")
    os.makedirs(root, exist_ok=True)
    return root


def locales_dir() -> str:
    return paths.LOCALES


def build_registry(window: MainWindow) -> Registry:
    """The commands the shell itself provides. Plugins add to this.

    Called again when the language changes: the palette was the one part of the
    window that stayed in English, because its entries were built once with
    their titles written in.
    """
    registry = window.registry
    for group in ("Podlibre", "Shows", "Plugins", "Tasks", "Preferences",
                  "Workflow"):
        registry.remove_where(group)
    # The keystroke, where the shell binds one, so the palette can say so. A
    # shortcut nobody is told about is a shortcut nobody uses.
    for command_id, title_key, where, key, run in (
            ("shows.open", "command.shows", "Shows", "",
             lambda: window.show_page("shows")),
            ("plugins.open", "command.plugins", "Plugins", "",
             lambda: window.show_page("plugins")),
            ("tasks.open", "command.tasks", "Tasks", "",
             lambda: window.show_page("tasks")),
            ("preferences.open", "command.preferences", "Preferences", "",
             lambda: window.show_page("preferences")),
            # Guarded: before an episode is open there is no workflow to go to,
            # and this used to land on a blank page.
            ("workflow.open", "command.workflow", "Workflow", "",
             lambda: window.show_page("workflow")
             if window.current_episode is not None
             else window.set_status(i18n.t("workflow.no_episode"))),
            ("view.sidebar", "command.sidebar", "Podlibre", "Ctrl+B",
             window.toggle_sidebar),
            ("app.quit", "command.quit", "Podlibre", "Ctrl+Q",
             QApplication.quit)):
        registry.register(command_id, i18n.t(title_key), run, where=where,
                          shortcut=key)
    return registry


def open_the_show(window: MainWindow, show) -> None:
    """Land on the show itself: what it holds, and the way into each episode.

    A show has files and episodes; an episode has fields and a workflow. There
    was nothing between the library and an episode's workflow, so opening a
    show dropped the user into whichever episode came first -- which is not
    what opening a show means.
    """
    if show is None:
        window.show_page("shows" if window.library.all() else "welcome")
        return
    window.show_the_show(
        show.title, show.directory, show.episodes(),
        author=show.show_field("author") or "",
        description=show.show_field("description") or "")


def open_episode(window: MainWindow, show, episode_id: int) -> None:
    """Draw one episode's workflow. How the palette opens an episode."""
    if show is None:
        return
    try:
        episode = show.episode(episode_id)
    except Exception as exc:                                # noqa: BLE001
        window.set_status(str(exc))
        return

    # The plugins' own activities, merged in: without them a plugin can never
    # take over a step, and every shipped step that needs one stays blocked.
    context = W.Context(show, episode.id, running=window.running_plugins)
    known = W.registry(window.plugin_activities())
    installed = window.installed_plugins()
    # One traversal: phase_progress already walks every activity, and counting
    # from its rows is two sums over a list that is already in hand.
    # The workflow this show uses, which the user may have edited or replaced,
    # rather than one way of working imposed on every podcast.
    rows = W.phase_progress(show.workflow(), known, context, installed)
    servable = [state for _phase, _state, entries in rows
                for _activity, state in entries
                if state != W.STATE_NEEDS_PLUGIN]
    done = sum(1 for state in servable if state == W.STATE_DONE)
    window.show_episode(
        episode.title,
        i18n.t("workflow.steps_done", done=done, total=len(servable)),
        rows, show_name=show.title, episode_id=episode.id,
        missing={activity.id: activity.missing(context)
                 for _phase, _state, entries in rows
                 for activity, state in entries
                 if state == W.STATE_NOT_READY})
    start_automatic(window, show, episode.id, known, context, installed)


def start_automatic(window, show, episode_id, known, context, installed) -> None:
    """Set off the steps that run themselves, now their inputs exist.

    Asked after every traversal, which is how an automatic step chains off a
    hand-made one: the user marks the audio imported, the workflow is drawn
    again, and transcription starts without being asked.

    Nothing is remembered about having started one. It will not be offered
    again while its task runs, nor once it is done, and both of those are read
    from the data -- so a crash loses nothing and repeats nothing.
    """
    for activity in W.waiting_to_start(show.workflow(), known, context,
                                       installed):
        plugin_id = window.plugin_for(activity.id)
        runner = window.runner_for(plugin_id) if plugin_id else None
        if runner is None:
            continue
        window.set_status(i18n.t("workflow.starting", step=activity.display_title(i18n.t)))
        runner.call(f"{plugin_id}.{activity.id}", episode_id=episode_id)


def add_workflow_editor(window: MainWindow, open_show) -> None:
    """The screen where a workflow is changed, and what saving does.

    *open_show* gives back the show that is open, or None. The editor is useless
    without one -- a workflow belongs to a podcast -- so the menu entry is off
    until there is one.
    """
    from .ui.screens import WorkflowEditor

    screen = WorkflowEditor()
    window.mount_page("workflow_editor", screen)

    def fill() -> None:
        show = open_show()
        if show is None:
            return
        scope = W.SCOPE_EPISODE
        screen.set_workflows(
            show.workflows(scope), W.registry(window.plugin_activities()),
            show.workflow(scope).id,
            {w.id for w in W.builtin_workflows(scope)})

    def use(workflow_id: str) -> None:
        show = open_show()
        if show is not None:
            show.use_workflow(workflow_id)

    def save(workflow_id: str, name: str, steps: list) -> None:
        show = open_show()
        if show is None:
            return
        show.save_workflow(W.Workflow(workflow_id, name,
                                      activity_ids=tuple(steps)))
        show.use_workflow(workflow_id)
        fill()
        window.set_status(i18n.t("editor.saved", name=name))

    def forget(workflow_id: str) -> None:
        show = open_show()
        if show is None:
            return
        show.delete_workflow(workflow_id)
        fill()

    screen.workflow_chosen.connect(use)
    screen.workflow_saved.connect(save)
    screen.workflow_deleted.connect(forget)
    # Filled when it is opened, so it reflects the plugins loaded by then.
    window.page_opened.connect(
        lambda key: fill() if key == "workflow_editor" else None)


def add_preferences(app, window: MainWindow, themes: dict, theme_id: str) -> None:
    """The Preferences screen, and what choosing something does."""
    from .ui.screens import PreferencesScreen

    screen = PreferencesScreen(themes, i18n.LANGUAGES, theme=theme_id,
                               language="en")
    window.mount_page("preferences", screen)

    def use_theme(key: str) -> None:
        app.setStyleSheet(theming.stylesheet(themes[key]))
        theming.use(themes[key])
        window.sidebar.use_colour(themes[key].colours["text_faint"])
        window.refresh_sidebar()
        screen.chose(theme=key)
        screen.retranslate()

    def use_language(code: str) -> None:
        i18n.set_language(locales_dir(), code)
        screen.chose(language=code)
        # Remembered so retranslate can tell the plugins, which keep their own
        # catalogues and cannot ask Podlibre which language it is in.
        window.language = code
        # Every screen in the stack redraws its own strings, this one included.
        window.retranslate()

    screen.theme_chosen.connect(use_theme)
    screen.language_chosen.connect(use_language)


def attach_show(window: MainWindow, show) -> None:
    """Tell the window which show is open, so it can search and list it.

    Callables rather than the show itself: the palette asks a question and gets
    episodes back, the sidebar asks for bookmarks, and neither learns what a
    show is or how to open one.
    """
    # Which show is open, beside which episode is: anything acting on "this
    # podcast" -- editing its workflow, in the first instance -- needs it.
    window.current_show = show
    window.palette.find_episodes = (
        (lambda query: show.find_episodes(query)) if show is not None else None)
    window.find_bookmarks = (
        (lambda: show.bookmarks()) if show is not None else None)

    # Drop what the previously open show connected, and nothing else. Calling
    # disconnect() with no argument would take listeners this did not make --
    # a test's, a plugin's -- with it, and Qt only warns when there was nothing
    # to drop, so the mistake is quiet. Each connection is remembered instead.
    for signal, slot in getattr(window, "_show_wiring", ()):
        signal.disconnect(slot)
    window._show_wiring = []

    if show is None:
        for command in ("episode.new", "episode.rename", "episode.delete",
                        "bookmark.add"):
            window.registry.remove(command)
        window.refresh_sidebar()
        return

    def wire(signal, slot):
        signal.connect(slot)
        window._show_wiring.append((signal, slot))

    wire(window.palette.episode_chosen,
         lambda episode_id: open_episode(window, show, episode_id))
    wire(window.bookmark_chosen,
         lambda bookmark_id: open_bookmark(window, show, bookmark_id))
    wire(window.bookmark_requested, lambda: add_bookmark(window, show))
    wire(window.bookmark_removed,
         lambda bookmark_id: remove_bookmark(window, show, bookmark_id))
    wire(window.episode_requested, lambda: new_episode(window, show))
    wire(window.episode_opened,
         lambda episode_id: open_episode(window, show, episode_id))
    wire(window.folder_requested, lambda: reveal_folder(window, show))

    for command in ("episode.new", "episode.rename", "episode.delete",
                    "bookmark.add"):
        window.registry.remove(command)
    window.registry.register(
        "episode.new", i18n.t("command.new_episode"),
        window.episode_requested.emit, where="Podlibre",
        keywords=("episode", "new", "create"))
    window.registry.register(
        "episode.rename", i18n.t("command.rename_episode"),
        lambda: rename_episode(window, show), where="Podlibre",
        keywords=("episode", "rename", "title"))
    window.registry.register(
        "episode.delete", i18n.t("command.delete_episode"),
        lambda: delete_episode(window, show), where="Podlibre",
        keywords=("episode", "delete", "remove"))
    window.registry.register(
        "bookmark.add", i18n.t("command.bookmark_here"),
        window.bookmark_requested.emit, shortcut="Ctrl+D",
        where="Podlibre", keywords=("bookmark", "mark", "remember"))
    window.refresh_sidebar()


def reveal_folder(window: MainWindow, show) -> None:
    """Open the show's folder in whatever the desktop uses for folders.

    A show is a folder, and saying so is most convincing when the application
    will actually show it to you.
    """
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    QDesktopServices.openUrl(QUrl.fromLocalFile(show.directory))
    window.set_status(show.directory)


def new_episode(window: MainWindow, show) -> None:
    """Make an episode and open it.

    The only way to create one by hand. Until this existed, a show made inside
    Podlibre had no episodes and no way to get any without installing a plugin,
    so the workflow -- which is the point of the application -- was unreachable
    from a standing start.
    """
    from PySide6.QtWidgets import QInputDialog

    title, said_yes = QInputDialog.getText(
        window, i18n.t("episode.title"), i18n.t("episode.prompt"))
    if not said_yes:
        return
    # An untitled episode is a real thing -- you often record before you name
    # it -- so an empty answer is accepted rather than refused.
    episode = show.add_episode(title.strip() or i18n.t("episode.untitled"))
    window.set_status(i18n.t("episode.added", title=episode.title))
    open_episode(window, show, episode.id)


def rename_episode(window: MainWindow, show) -> None:
    """Give the episode on screen a different name.

    The title is an ordinary field, so this is set_field and a redraw. The slug
    deliberately does not follow: it names the folder the audio sits in, and
    renaming an episode should not move files on disk.
    """
    from PySide6.QtWidgets import QInputDialog

    episode_id = window.current_episode
    if episode_id is None:
        window.set_status(i18n.t("episode.needs_one"))
        return
    episode = show.episode(episode_id)
    title, said_yes = QInputDialog.getText(
        window, i18n.t("command.rename_episode"), i18n.t("episode.prompt"),
        text=episode.title)
    if not said_yes or not title.strip():
        return
    show.set_field(F.EPISODE, episode_id, "title", title.strip())
    open_episode(window, show, episode_id)
    window.set_status(i18n.t("episode.renamed", title=title.strip()))


def delete_episode(window: MainWindow, show) -> None:
    """Remove the episode on screen, after asking.

    The audio folder is left where it is. Deleting hours of recording as a side
    effect of tidying a list is not forgiven, so removing the files stays a
    separate and louder decision -- the dialog says as much.
    """
    from PySide6.QtWidgets import QMessageBox

    episode_id = window.current_episode
    if episode_id is None:
        window.set_status(i18n.t("episode.needs_one"))
        return
    episode = show.episode(episode_id)
    answer = QMessageBox.question(
        window, i18n.t("command.delete_episode"),
        i18n.t("episode.confirm_delete", title=episode.title),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel)
    if answer != QMessageBox.StandardButton.Yes:
        return

    show.remove_episode(episode_id)
    window.set_status(i18n.t("episode.deleted", title=episode.title))
    window.refresh_sidebar()        # its bookmarks went with it
    open_the_show(window, show)


def remove_bookmark(window: MainWindow, show, bookmark_id: int) -> None:
    """Take one back off. Cheap to undo by making it again, so nothing asks."""
    gone = [b for b in show.bookmarks() if b.id == bookmark_id]
    show.remove_bookmark(bookmark_id)
    window.refresh_sidebar()
    if gone:
        window.set_status(i18n.t("bookmark.gone", label=gone[0].label))


def open_bookmark(window: MainWindow, show, bookmark_id: int) -> None:
    """Go where a bookmark points."""
    wanted = [b for b in show.bookmarks() if b.id == bookmark_id]
    if not wanted:
        window.refresh_sidebar()        # it was deleted underneath us
        return
    bookmark = wanted[0]
    open_episode(window, show, bookmark.episode_id)
    if bookmark.at_ms is not None:
        # The editor that can seek to it is Milestone 4. Saying where it points
        # is honest; silently opening the episode and ignoring the moment is not.
        window.set_status(i18n.t("bookmark.at", label=bookmark.label,
                                 episode=bookmark.episode_title))


def add_bookmark(window: MainWindow, show) -> None:
    """Bookmark the episode on screen, from the palette or Ctrl+D."""
    episode_id = window.current_episode
    if episode_id is None:
        window.set_status(i18n.t("bookmark.needs_episode"))
        return
    from PySide6.QtWidgets import QInputDialog

    episode = show.episode(episode_id)
    label, said_yes = QInputDialog.getText(
        window, i18n.t("bookmark.title"), i18n.t("bookmark.prompt"),
        text=episode.title)
    if not said_yes or not label.strip():
        return
    show.add_bookmark(episode_id, label)
    window.refresh_sidebar()
    window.set_status(i18n.t("bookmark.added", label=label.strip()))


def forget_show(window: MainWindow, path: str) -> None:
    """Take a show out of the library. The folder on disk is never touched.

    Removing is not deleting, and the status line says which happened, because
    the two are easy to confuse and only one of them is recoverable.
    """
    entry = window.library.find(path)
    window.library.remove(path)
    window.refresh_sidebar()
    window.set_status(i18n.t("shows.forgotten",
                             name=entry.name if entry else os.path.basename(path)))


def open_show(window: MainWindow, path: str) -> None:
    """Open a show from the library and show its first episode's workflow."""
    try:
        show = Show.open(path)
    except Exception as exc:                                # noqa: BLE001
        window.set_status(f"{os.path.basename(path)}: {exc}")
        return
    window.library.add(path)
    window.refresh_sidebar()
    attach_show(window, show)
    open_the_show(window, show)


def plugin_directories(extra=()) -> list[tuple[str, bool]]:
    """``[(path, bundled), …]`` — the plugins to start.

    Bundled ones first, then anything named with --plugin-dir, which is how a
    plugin author runs the one they are writing. Only bundled plugins may ask
    for ``native``; one loaded from a folder is an ordinary installed plugin and
    is held to the same rules as anyone else's.
    """
    found = []
    root = paths.PLUGINS
    if os.path.isdir(root):
        for name in sorted(os.listdir(root)):
            directory = os.path.join(root, name)
            if os.path.isfile(os.path.join(directory, "plugin.toml")):
                found.append((directory, True))
    for directory in extra:
        if not os.path.isfile(os.path.join(directory, "plugin.toml")):
            print(f"{directory}: no plugin.toml, so there is no plugin here")
            continue
        found.append((directory, False))
    return found


def start_plugins(window: MainWindow, show, tasks=None, consent=None,
                  extra=()) -> list[PluginRunner]:
    """Start every bundled plugin, each in a process of its own.

    A plugin that fails to load says so on its screen and costs nothing else:
    the window is already drawn by the time any of this happens.
    """
    runners = []
    for directory, bundled in plugin_directories(extra):
        # The plugin's own catalogue, before its manifest: an activity it
        # declares is named from there, and loading the manifest without it
        # leaves the name as `activity.<id>.title` wherever it is shown.
        catalogue = i18n.load(os.path.join(directory, "locales"))
        try:
            manifest = load_manifest(directory, bundled=bundled,
                                     translate=catalogue.get)
        except Exception as exc:                            # noqa: BLE001
            print(f"{os.path.basename(directory)}: {exc}")
            continue

        # Ask about anything new, then start the plugin with exactly what the
        # user allowed — which may be nothing, and it still loads.
        asking = consent.needs_asking(manifest) if consent else ()
        if asking:
            from .ui.screens import PermissionDialog
            allowed = set(consent.allowed(manifest.id))
            allowed.update(PermissionDialog.ask(manifest, asking, window))
            consent.grant(manifest.id, manifest.version, allowed)
        grant = Grant(plugin=manifest.id, asked=manifest.permissions,
                      allowed=frozenset(consent.allowed(manifest.id)
                                        if consent else
                                        manifest.permissions.names))
        runner = PluginRunner(directory, bundled=bundled, show=show, tasks=tasks,
                              grant=grant, manifest=manifest, parent=window)
        if window.tasks_page is not None:
            runner.progressed.connect(
                lambda *_: window.tasks_page.something_changed())
        # A Qt signal, so this arrives on the thread that draws. The registry's
        # own listeners fire on whichever thread the plugin runs on.
        runner.progressed.connect(lambda *_: window.refresh_status())
        for surface in manifest.surfaces:
            if surface.kind != "screen" or not surface.view:
                continue
            widgets = load_view(manifest.view_path(surface))
            window.mount_plugin_screen(manifest.id, manifest.name, widgets,
                                       runner, translate=catalogue.get)
            window.registry.register(
                f"{manifest.id}.open", f"Go to {manifest.name}",
                lambda key=manifest.id: window.show_page(key),
                where=manifest.name)
        runner.start()
        runners.append((manifest, runner))

    if window.plugins_page is not None:
        window.plugins_page.set_plugins([(m, "running") for m, _ in runners])
        versions = {m.id: m.version for m, _ in runners}
        window.plugins_page.permission_changed.connect(
            lambda plugin, capability, allowed:
            _set_permission(window, consent, versions, plugin, capability, allowed))
    if window.tasks_page is not None:
        # So a running task says "RSS Import" rather than "rss_import".
        window.tasks_page.owner_names = {m.id: m.name for m, _ in runners}
    window.remember_activities(
        {a.id: m.id for m, _ in runners for a in m.activities},
        [a for m, _ in runners for a in m.activities],
        {m.id: runner for m, runner in runners})
    return [runner for _, runner in runners]


def _set_permission(window, consent, versions: dict, plugin: str,
                    capability: str, allowed: bool) -> None:
    """Give a right or take it back.

    Either way it applies the next time the plugin starts: a running plugin
    already holds the context it was given, and quietly pulling a capability
    out from under it mid-call is a worse failure than waiting.
    """
    if allowed:
        consent.grant(plugin, versions.get(plugin, ""),
                      consent.allowed(plugin) | {capability})
    else:
        consent.revoke(plugin, capability)

    name = capability_words(capability)[0]
    window.set_status(i18n.t("plugins.granted" if allowed else "plugins.taken_back",
                             capability=name, plugin=plugin))


USAGE = """podlibre [options] [show folder]

  --plugin-dir PATH   load a plugin from PATH as well as the bundled ones,
                      which is how you develop one
  --theme NAME        light or dark, or any theme in themes/
  --language CODE     en fr de nl it es
  --help              this
"""


def parse_arguments(argv: list[str]) -> dict:
    """What was asked for on the command line.

    Hand-written rather than argparse: there are four options and argparse
    would be more lines than this, with a help message nobody wrote.
    """
    options = {"show": None, "plugin_dirs": [], "theme": None, "language": None}
    rest = list(argv)
    while rest:
        argument = rest.pop(0)
        if argument in ("-h", "--help"):
            options["help"] = True
        elif argument == "--plugin-dir" and rest:
            options["plugin_dirs"].append(os.path.abspath(rest.pop(0)))
        elif argument == "--theme" and rest:
            options["theme"] = rest.pop(0)
        elif argument == "--language" and rest:
            options["language"] = rest.pop(0)
        elif argument.startswith("-"):
            raise SystemExit(f"podlibre: no such option {argument}\n\n{USAGE}")
        else:
            options["show"] = os.path.abspath(argument)
    return options


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # A frozen Podlibre is also its own plugin host: there is no python in the
    # bundle to run `-m podlibre.host` with, so the executable re-runs itself
    # with this flag. It must be the first thing checked -- no window, no theme,
    # no QApplication, because stdout belongs to the protocol from here on.
    if argv and argv[0] == HOST_FLAG:
        from .host import main as host_main
        return host_main(argv[1:])

    app = QApplication(sys.argv)
    app.setOrganizationName(ORGANISATION)
    app.setApplicationName(APPLICATION)
    # The window, the taskbar and the switcher. An SVG so it is drawn at
    # whatever size the desktop asks for rather than scaled from one bitmap.
    if os.path.exists(paths.ICON):
        app.setWindowIcon(QIcon(paths.ICON))

    options = parse_arguments(argv)
    if options.get("help"):
        print(USAGE)
        return 0

    i18n.set_language(locales_dir(),
                      options["language"]
                      or os.environ.get("PODLIBRE_LANGUAGE", "en"))
    _use_interface_font(app)
    themes = theming.discover(paths.THEMES)
    chosen = themes.get(options["theme"]
                        or os.environ.get("PODLIBRE_THEME", "light")) or next(
        iter(themes.values()))
    app.setStyleSheet(theming.stylesheet(chosen))
    theming.use(chosen)

    library = Library(os.path.join(state_dir(), "library.json"))
    consent = Consent(os.path.join(state_dir(), "consent.json"))
    tasks = TaskRegistry()
    window = MainWindow(library=library, tasks=tasks, consent=consent)
    # The sidebar's remove cross is painted, so its colour comes as a value.
    window.sidebar.use_colour(chosen.colours["text_faint"])
    build_registry(window)
    # So the palette follows the language, which it never did: its entries were
    # built once, with their titles written in English.
    window.rebuild_commands = lambda: build_registry(window)

    show = None
    if options["show"]:
        show = Show.open(options["show"])
        library.add(options["show"])
        window.refresh_sidebar()

    window.shows_page.opened.connect(lambda path: open_show(window, path))
    window.show_requested.connect(lambda path: open_show(window, path))
    window.show_forgotten.connect(lambda path: forget_show(window, path))
    window.welcome_page.create_requested.connect(window.shows_page.create)
    # Through the activity, not a plugin name: whichever plugin declares
    # `import_show` serves it, and the window already maps activity -> plugin.
    window.welcome_page.import_requested.connect(
        lambda: window.open_activity("import_show",
                                     fallback=window.shows_page.create))
    add_preferences(app, window, themes, chosen.id)
    add_workflow_editor(window, lambda: window.current_show)
    runners = start_plugins(window, show, tasks, consent,
                            extra=options["plugin_dirs"])
    attach_show(window, show)
    # After the plugins, so the workflow knows which steps anything can serve.
    open_the_show(window, show)
    app.aboutToQuit.connect(lambda: [r.stop() for r in runners])


    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
