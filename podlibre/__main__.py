"""
Starting Podlibre.

    python -m podlibre

Builds the window, applies a theme, registers the commands the shell itself
provides, and opens whatever was open last. Plugins are found and registered
here too -- they share this process, so anything slow one of them does belongs
on a thread of its own.
"""
from __future__ import annotations

import logging
import os
import platform
import sqlite3
import sys
from collections import Counter
from contextlib import contextmanager

from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import __version__
from . import workflow as W
from . import fields as F
from . import i18n, log, notice, paths
from .commands import Registry, score
from . import hookspecs, loader, plugin
from .settings import Settings
from .library import Library
from .tasks import TaskRegistry
from .show import Show, ShowError, beside
from .ui import icons, theme as theming
from .ui.recents import (LANGUAGE, LAST_PAGE, OPEN_ON, TEXT_SIZE, THEME,
                         Recents, key as recents_key)
from .ui.screens import (DOCUMENTATION, HomeCard, HomeEpisode, HomeScreen,
                         Step)
from .ui.fields_editor import in_declared_order, label_for
from .ui.window import MainWindow

ORGANISATION = "Ad Aures"
APPLICATION = "Podlibre"
#: Reverse-DNS, and the basename of `org.podlibre.Podlibre.desktop`.
#:
#: Qt sends this to Wayland as the window's `app_id`, which is how a desktop
#: tells one application from another: it looks for `<app_id>.desktop`. Without
#: it the window announces itself as whatever started it -- `python3`, running
#: from source -- so the desktop cannot match the window to the thing it
#: launched. The visible result is no icon in the dock, and a launcher whose
#: cursor spins until it times out waiting for a window it never recognises.
#:
#: X11 is separate and not covered by this: there `WM_CLASS` is built from
#: argv[0] and the application name, which is why the desktop entry also
#: carries `StartupWMClass=Podlibre` for an X11 session.
APP_ID = "org.podlibre.Podlibre"


def _use_interface_font(app, points: float = theming.BASE_SIZE) -> None:
    """Cantarell if the machine has it, else the best thing it does have,
    at *points*.

    Qt's default is whatever "Sans Serif" resolves to, which is usually a face
    chosen for documents rather than interfaces and makes the whole application
    look unconsidered.

    The size is set here as well as in the stylesheet, because a widget the
    sheet does not name -- a menu, a dialog, a plugin's own -- is drawn in
    the application font and would stay at the default size.
    """
    from PySide6.QtGui import QFont, QFontDatabase
    families = set(QFontDatabase.families())
    font = QFont(app.font())
    for name in theming.FONT_NAMES:
        if name in families:
            font = QFont(name)
            break
    font.setPointSizeF(points)
    app.setFont(font)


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


def build_registry(window: MainWindow) -> Registry:
    """The commands the shell itself provides. Plugins add to this.

    Called again when the language changes: the palette was the one part of the
    window that stayed in English, because its entries were built once with
    their titles written in.
    """
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    registry = window.registry
    for group in ("Podlibre", "Shows", "Plugins", "Tasks", "Settings",
                  "Workflow"):
        registry.remove_where(group)
    # The keystroke, where the shell binds one, so the palette can say so. A
    # shortcut nobody is told about is a shortcut nobody uses.
    for command_id, title_key, where, key, run in (
            ("nav.home", "command.home", "Podlibre", "",
             window.go_home),
            ("shows.open", "command.shows", "Shows", "",
             lambda: window.show_page("shows")),
            ("bookmarks.open", "nav.bookmarks", "Shows", "",
             window.open_bookmarks),
            ("plugins.open", "command.plugins", "Plugins", "",
             lambda: window.open_settings("nav.plugins")),
            ("tasks.open", "command.tasks", "Tasks", "",
             lambda: window.open_panel("tasks")),
            ("log.open", "command.log", "Tasks", "",
             lambda: window.open_panel("log")),
            ("settings.open", "command.settings", "Settings", "Ctrl+,",
             window.open_settings),
            # A podcast has a workflow as well as an episode, so this needs
            # only a show. It is still guarded: with nothing open at all the
            # page has nothing on it.
            ("workflow.open", "command.workflow", "Workflow", "",
             lambda: window.show_page("workflow")
             if window.current_show is not None
             else window.set_status(i18n.t("workflow.no_episode"))),
            ("view.sidebar", "command.sidebar", "Podlibre", "Ctrl+B",
             window.toggle_sidebar),
            ("view.workflow_bar", "command.workflow_bar", "Podlibre",
             "Ctrl+Shift+B", window.toggle_workflow_bar),
            ("view.fullscreen", "command.fullscreen", "Podlibre", "F11",
             window.toggle_fullscreen),
            ("view.panel", "command.panel", "Podlibre", "F12",
             window.toggle_panel),
            # Both of these lived only on the menu button that has gone. The
            # palette is where everything else is reached from, so they are
            # findable rather than merely still present.
            ("workflow.edit", "menu.edit_workflow", "Workflow", "",
             window.open_workflow_editor),
            ("app.about", "menu.about", "Podlibre", "",
             window.about_requested.emit),
            ("app.quit", "command.quit", "Podlibre", "Ctrl+Q",
             window.quit)):
        registry.register(command_id, i18n.t(title_key), run, where=where,
                          shortcut=key)
    # Reading more, which the field could not reach at all: the home page
    # offers it and nothing else did. With the words somebody would type
    # for it that are not in its name.
    registry.register(
        "help.open", i18n.t("command.help"),
        lambda: QDesktopServices.openUrl(QUrl(DOCUMENTATION)),
        where="Podlibre",
        keywords=("help", "documentation", "manual", "guide"))
    return registry


def find_shows(library, query: str) -> list:
    """``[(name, folder), …]`` from the library, best match first.

    Scored by the same matcher the commands use, so the same letters find
    the same kind of thing wherever they are typed. Here rather than in
    the palette because the library is the launcher's to know about.
    """
    scored = []
    for entry in library.all():
        rank = score(entry.name, query)
        if rank is not None:
            scored.append((rank, entry.name.lower(), entry))
    scored.sort(key=lambda row: row[:2])
    return [(entry.name, entry.path) for _rank, _name, entry in scored]


def offer_workflows(window: MainWindow, show, scope: str) -> None:
    """Tell the strip which workflow this is, and what else it could be.

    At the level that is on screen: a podcast is made one way and its
    episodes another, and the menu offers the workflows of whichever of
    those the strip is drawing.

    Only the ones that would work. A workflow every step of which needs a
    plugin nobody has is an empty strip and a dead end, so it is not in
    the menu until something can serve a step of it.
    """
    offered = window.plugin_workflows()
    current = show.workflow(scope, offered)
    choices = W.workable(show.workflows(scope, offered),
                         W.registry(window.plugin_activities()),
                         window.installed_plugins())
    window.top_bar.offer_workflows(
        [(one.id, one.name) for one in choices],
        current.id if current is not None else "", scope)


def choose_workflow(window: MainWindow, scope: str, workflow_id: str) -> None:
    """Make this podcast -- or its episodes -- another way.

    The choice is kept in the show file, so it survives being closed and
    travels with the folder. Everything on screen is drawn from the show
    file, so drawing it again is all there is to do.
    """
    show = window.current_show
    if show is None:
        return
    show.use_workflow(workflow_id, scope, window.plugin_workflows())
    if scope == W.SCOPE_EPISODE and window.current_episode is not None:
        draw_the_episode(window, show, window.current_episode, announce=False)
    else:
        show_ribbon(window, show)


def show_ribbon(window: MainWindow, show):
    """Draw the podcast's own workflow: the strip, and the page behind it.

    A podcast is made as well as an episode is -- describe it, work through
    its episodes, publish it -- so it has a workflow of its own, and the two
    are drawn by the same engine from the same kind of rows.

    The page as well as the strip, because the page is where a step is read
    with its state and its reason beside it.
    """
    if show is None:
        return
    known = W.registry(window.plugin_activities())
    context = W.Context(show, None, running=window.running_plugins)
    rows = W.phase_progress(
        show.workflow(W.SCOPE_SHOW, window.plugin_workflows()),
        known, context, window.installed_plugins(), window.current_step)
    window.top_bar.show_phases(rows)
    offer_workflows(window, show, W.SCOPE_SHOW)

    steps = [(activity, state) for _phase, _state, entries in rows
             for activity, state in entries]
    done = sum(1 for _activity, state in steps if state == W.STATE_DONE)
    # Filled rather than opened: this runs when a show is opened, and
    # opening a show lands on the work. The page is there for when the strip,
    # the command or the back button sends somebody to it.
    window.workflow_page.show_workflow(
        show.title,
        i18n.t("workflow.steps_done", done=done, total=len(steps)), rows,
        missing={activity.id: activity.missing(context)
                 for activity, state in steps
                 if state == W.STATE_NOT_READY})


def show_start_ribbon(window: MainWindow) -> None:
    """Draw the application's own workflow: make a podcast, or import one.

    The home page is not inside a podcast, so the level above it is the
    application itself. The strip used to go on showing the workflow of the
    podcast the user was last in, which is a map of work on something
    nothing on the page below it names -- and making a podcast was a button
    in the page's own band, the one step of any workflow that was not on the
    strip with the others.
    """
    known = W.registry(window.plugin_activities())
    context = W.Context(window.current_show, None,
                        running=window.running_plugins)
    rows = W.phase_progress(W.START, known, context,
                            window.installed_plugins(), window.current_step)
    window.top_bar.show_phases(rows)
    # No choices: this workflow is builtin and the same for everybody, and
    # the strip hides the menu that would offer it at this level.
    window.top_bar.offer_workflows([], "", W.SCOPE_APP)


def redraw_workflow(window: MainWindow, show) -> None:
    """Draw the workflow again for whichever level is open.

    What changing page needs: the step you have open reads as `started`, and
    that is the one state taken from the window rather than from the show
    file. Neither of these moves the page, so this cannot send anybody
    anywhere -- it only re-reads what is there.
    """
    if window.current_page() == "home":
        # Not inside a podcast: the strip there is the application's own
        # workflow, drawn when the page opens by the wiring in
        # `wire_the_home_page`, and nothing in a show file can change it.
        return
    if show is None:
        return
    if window.current_episode is not None:
        draw_the_episode(window, show, window.current_episode, announce=False)
    else:
        show_ribbon(window, show)


def draw_the_show(window: MainWindow, show) -> None:
    """The podcast on screen: its strip, its workflow page, its own page.

    What opening a podcast draws, and what coming back up out of an episode
    goes back to. Where the user then lands is the caller's business: opening
    a podcast goes on to the work, and coming up from an episode stops here,
    on the page that lists the episodes.
    """
    show_ribbon(window, show)
    window.show_the_show(
        show.title, show.directory, show.episodes(),
        author=show.show_field("author") or "",
        description=show.show_field("description") or "")


def open_the_show(window: MainWindow, show) -> None:
    """Open a podcast: its own page drawn, and its first step opened.

    A show has files and episodes; an episode has fields and a workflow. There
    was nothing between the library and an episode's workflow, so opening a
    show dropped the user into whichever episode came first -- which is not
    what opening a show means.

    The podcast's page is drawn either way, because that page is the
    `episodes` step of its workflow and the trail goes back to it.
    """
    draw_the_show(window, show)
    window.open_first_step()


def open_episode(window: MainWindow, show, episode_id: int,
                 announce: bool = True) -> None:
    """Draw one episode's workflow and land on the work.

    How the palette, the show's page, a bookmark and the home page open an
    episode -- and, because it is all of them, where an opening is recorded
    for the home page's own order.
    """
    if draw_the_episode(window, show, episode_id, announce):
        if window.recents is not None:
            window.recents.opened(show.directory, episode_id)
            # The episode just moved to the front of the home page's second
            # wall, and that page is not the one being opened.
            window.note_library_change()
        window.open_first_step()


def artwork(window: MainWindow, show, episode_id: int):
    """The episode's own picture, or the podcast's.

    Its own first, because an episode that has one has it for a reason --
    a guest, a series, a one-off. The podcast's when it has none, which is
    the usual case: most feeds never fill the episode field, and a player
    drawing an empty square beside a podcast that has a cover is the drawer
    failing to recognise what it is playing.
    """
    own = show.field(F.EPISODE, episode_id, "image")
    if own:
        drawn = window.cover_at(beside(show.directory, own))
        if not drawn.isNull():
            return drawn
    return window.cover_for(show.directory)


def draw_the_episode(window: MainWindow, show, episode_id: int,
                     announce: bool = True) -> bool:
    """One episode's workflow on screen, without moving the page.

    What a redraw after a field was written needs: a step's state is read
    from the data, so writing one means drawing the workflow again -- and
    doing that by opening the episode again landed the user on its first
    step, so editing a field and pressing Tab threw you onto the Import
    audio page.

    *announce* is false when redrawing after a plugin was switched: the open
    episode did not change, so telling every plugin about it again is work
    none of them asked for. The one plugin that does need telling is the one
    that was just switched on, and `switch_plugin` tells it directly.

    Gives back whether there was an episode to draw.
    """
    if show is None:
        return False
    try:
        episode = show.episode(episode_id)
    except Exception as exc:                                # noqa: BLE001
        window.set_status(str(exc))
        return False

    # The plugins' own activities, merged in: without them a plugin can never
    # take over a step, and every shipped step that needs one stays blocked.
    context = W.Context(show, episode.id, running=window.running_plugins)
    known = W.registry(window.plugin_activities())
    installed = window.installed_plugins()
    # One traversal: phase_progress already walks every activity, and counting
    # from its rows is two sums over a list that is already in hand.
    # The workflow this show uses, which the user may have edited or replaced,
    # rather than one way of working imposed on every podcast.
    rows = W.phase_progress(show.workflow(offered=window.plugin_workflows()),
                            known, context, installed, window.current_step)
    # The podcast's own steps as well, for the strip: making a podcast is
    # working through its episodes, so one episode's workflow is half the
    # picture. Its own context, because the podcast's steps are judged
    # against the podcast and not against whichever episode is open.
    show_rows = W.phase_progress(
        show.workflow(W.SCOPE_SHOW, window.plugin_workflows()), known,
        W.Context(show, None, running=window.running_plugins),
        installed, window.current_step)
    offer_workflows(window, show, W.SCOPE_EPISODE)
    # Flattened once and used three times: the count, the tooltips, and the
    # automatic steps. Each of those used to walk the rows again, and the last
    # of them traversed the whole workflow a second time.
    steps = [(activity, state) for _phase, _state, entries in rows
             for activity, state in entries]

    done = sum(1 for _activity, state in steps if state == W.STATE_DONE)
    window.draw_episode(
        episode.title,
        i18n.t("workflow.steps_done", done=done, total=len(steps)),
        rows, show_name=show.title, episode_id=episode.id,
        missing={activity.id: activity.missing(context)
                 for activity, state in steps
                 if state == W.STATE_NOT_READY},
        show_rows=show_rows)
    # The drawer's player: the clips in the order they play, with the
    # lengths the show file already holds, so nothing is decoded to draw the
    # bar.
    window.player.set_episode(
        episode.title,
        [(clip.path, clip.duration_ms) for clip in show.clips(episode.id)],
        artwork(window, show, episode.id))
    # Plugins learn which episode is open the way they learn everything else.
    if announce:
        window.emit_event("current_info",
                          dict(show.all_fields(F.EPISODE, episode.id),
                               id=episode.id, title=episode.title))
    start_automatic(window, episode.id, steps)
    return True


def start_automatic(window, episode_id, steps) -> None:
    """Set off the steps that run themselves, now their inputs exist.

    Asked after every traversal, which is how an automatic step chains off a
    hand-made one: the user marks the audio imported, the workflow is drawn
    again, and transcription starts without being asked.

    Nothing is remembered about having started one. It will not be offered
    again while its task runs, nor once it is done, and both of those are read
    from the data -- so a crash loses nothing and repeats nothing.
    """
    for activity in W.waiting_to_start(steps):
        if window.plugin_for(activity.id) is None:
            continue
        window.set_status(i18n.t("workflow.starting",
                                 step=activity.display_title(i18n.t)))
        # Over the bus, like everything else a plugin is told. The plugin that
        # serves the step recognises its own id and the others ignore it.
        window.emit_event("start_activity", {"activity": activity.id,
                                             "episode_id": episode_id})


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
        offered = window.plugin_workflows()
        known = W.registry(window.plugin_activities())
        installed = window.installed_plugins()
        screen.set_workflows(
            W.workable(show.workflows(scope, offered), known, installed),
            known,
            show.workflow(scope, offered).id,
            {w.id for w in W.builtin_workflows(scope)},
            offered={w.id for w in offered}, installed=installed)

    def use(workflow_id: str) -> None:
        show = open_show()
        if show is not None:
            show.use_workflow(workflow_id, offered=window.plugin_workflows())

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


def add_notice(window: MainWindow, language: str) -> None:
    """Put the project's own message on the home page, and go and get it.

    What shipped, or what was fetched last time, is drawn at once; the
    repository is asked on a thread of its own and replaces it when it
    answers. Kept on the window so the fetcher outlives this function --
    a QObject nobody holds is collected, and its signal with it.
    """
    window.notice = notice.Notice(QSettings(), language, window)
    window.notice.arrived.connect(window.home_page.show_notice)
    window.home_page.show_notice(window.notice.now())
    window.notice.begin()


def add_about(window: MainWindow) -> None:
    """What the About command opens. It reached nothing at all before."""
    from .ui.screens import AboutWindow

    def show_it() -> None:
        AboutWindow(__version__, window).exec()

    window.about_requested.connect(show_it)


#: The size the interface was designed against, and what a launch with
#: nothing chosen draws at.
DEFAULT_TEXT_SIZE = "normal"


def text_size() -> str:
    """The name of the size the interface is drawn at: one of
    `theme.TEXT_SIZES`, and the middle one unless somebody chose."""
    said = QSettings().value(TEXT_SIZE, DEFAULT_TEXT_SIZE)
    return said if said in theming.TEXT_SIZES else DEFAULT_TEXT_SIZE


#: The theme a launch with nothing chosen draws.
DEFAULT_THEME = "light"


def default_theme(themes: dict) -> str:
    """The id to fall back to: the light one, or whatever else is there.

    A theme is a file in a folder somebody can edit, so even the shipped one
    is not certain to be present.
    """
    return DEFAULT_THEME if DEFAULT_THEME in themes else next(iter(themes))


def chosen_theme(themes: dict) -> str:
    """The theme chosen last time, if it is still on disk.

    Checked against what was found rather than trusted: the name remembered
    here may belong to a theme that has since been taken out of the folder,
    and a window with no stylesheet at all is not the answer to that.
    """
    said = QSettings().value(THEME, "")
    return said if said in themes else ""


def chosen_language() -> str:
    """The language chosen last time, if it is one Podlibre still ships."""
    said = QSettings().value(LANGUAGE, "")
    return said if said in i18n.LANGUAGES else ""


def where_to_open() -> str:
    """Which of the two it is. The home page unless somebody said
    otherwise, because that is the page that says what to do next."""
    return "last" if QSettings().value(OPEN_ON, "home") == "last" else "home"


def start_at(window: MainWindow, show) -> None:
    """Put Podlibre on the page it opens with.

    A podcast named on the command line is the one to open, whatever the
    setting says: asking for one by name is asking for that one. Otherwise
    it is the home page -- the page that says what to do next -- unless the
    setting asks for where you left off.

    It used to be neither. A launch with anything at all in the library
    landed on All shows, and the setting only chose whether a podcast was
    then opened on top of that; choosing the home page did nothing, because
    nothing ever took the window there.
    """
    if show is not None:
        open_the_show(window, show)
    elif where_to_open() == "last":
        resume(window)
    else:
        window.show_page("home")


def resume(window: MainWindow) -> None:
    """Open what was open when Podlibre was last closed.

    The podcast or the episode first -- a page inside a podcast means
    nothing without it -- and then the page itself, if it is one this
    build still has. Anything missing is a home page, which is where
    Podlibre opens by default anyway.
    """
    said = window.recents.last() if window.recents is not None else None
    if said is None:
        return
    path, episode_id = said
    if not os.path.isdir(path):
        return
    # Read before anything is opened: opening a podcast goes to its first
    # step, and that is a page like any other -- it would overwrite the one
    # being restored a moment before it was asked for.
    page = QSettings().value(LAST_PAGE, "")
    if episode_id is None:
        open_show(window, path)
    else:
        open_show_at(window, path, episode_id)
    if page and page in window.pages:
        window.show_page(page, remember=False)


def forget_settings(window: MainWindow) -> None:
    """Everything the user chose, forgotten: back to a first run.

    Two files, because the preferences live in two places. Qt's own holds what
    the window remembers -- the theme, the language, the text size, where
    Podlibre opens, the home page's order and its pins, the sidebar and the
    strip -- and `settings.json` holds which plugins are switched off,
    whatever each plugin kept for itself, and which plugin serves a step two
    of them declare.

    The library goes with them, so the home page is as empty as it was on
    the first run -- but removing is not deleting: no folder is opened, let
    alone written, and a podcast comes back by pointing at its folder. The
    recordings are the work; all of this is only what Podlibre remembers
    about itself.
    """
    # Switched off is a setting like any other, so they come back on -- and
    # they are loaded here and now rather than at the next launch, because a
    # Plugins screen reading "on" over a plugin that is not running would be a
    # worse answer than the one it replaced. Before the clearing, not after:
    # switching one on writes that down, and the file is to be left empty.
    for plugin_id in list(window.settings):
        switch_plugin(window, window.current_show, plugin_id, True)
    # The home page's own record before the file it lives in. `Recents` keeps
    # a copy in memory and writes the whole of it back the next time anything
    # is opened, so clearing the file alone would bring the pins and the
    # removals straight back.
    if window.recents is not None:
        window.recents.clear()
    # Through the window, which holds the `QSettings` that outlives this:
    # clearing a fresh one leaves the window's own copy to be written at
    # exit, and the size and the place came back with it.
    window.forget_what_it_remembers()
    window.settings.clear()
    # The list of where podcasts are. Forgetting the home page's order while
    # keeping the podcasts it is an order of would be half a reset.
    window.library.clear()


def add_settings(app, window: MainWindow, themes: dict, theme_id: str) -> None:
    """The Settings page, and what choosing something on it does.

    Built here rather than in the window because this is what knows the
    themes on disk and the catalogues beside them. The plugins pane is the
    window's own screen, which the launcher fills: it is a section of
    Settings now rather than an entry in the sidebar, the way a browser
    keeps its extensions behind the same list.
    """
    from .ui.screens import PreferencesScreen

    screen = PreferencesScreen(themes, i18n.LANGUAGES, theme=theme_id,
                               language=window.language,
                               start=where_to_open(), text=text_size())
    window.settings_page.add_pane("prefs.title", screen, first=True)

    #: Which theme is applied, so a change of text size can draw the sheet
    #: again without being told twice which theme it is drawing.
    applied = {"theme": theme_id}

    def redraw() -> None:
        """The sheet again, at the theme and the size now in force.

        Both are in one sheet -- every size in it is a multiple of the
        base -- so either choice means writing the whole thing out again.
        """
        points = theming.point_size(text_size())
        _use_interface_font(app, points)
        app.setStyleSheet(theming.stylesheet(themes[applied["theme"]],
                                             points))

    # `remember=False` applies a choice without writing it down, which is
    # what the reset below needs: it has just emptied the file, and the
    # defaults it then draws are what an empty file already means.
    def use_theme(key: str, *, remember: bool = True) -> None:
        if remember:
            QSettings().setValue(THEME, key)
        applied["theme"] = key
        redraw()
        theming.use(themes[key])
        # Every icon on screen is a pixmap painted in the old theme's ink
        # until it is drawn again.
        icons.repaint(window)
        window.refresh_sidebar()
        screen.chose(theme=key)

    def use_language(code: str, *, remember: bool = True) -> None:
        if remember:
            QSettings().setValue(LANGUAGE, code)
        i18n.set_language(paths.LOCALES, code)
        screen.chose(language=code)
        # Remembered so retranslate can tell the plugins, which keep their own
        # catalogues and cannot ask Podlibre which language it is in.
        window.language = code
        # Every screen in the stack redraws its own strings, this one included.
        window.retranslate()

    def use_start(where: str) -> None:
        QSettings().setValue(OPEN_ON, where)
        screen.chose(start=where)

    def use_text_size(named: str, *, remember: bool = True) -> None:
        """Draw everything at the new size, and remember it.

        The icons as well: each is a pixmap painted at the size it was
        asked for, and they are drawn beside the words.
        """
        if remember:
            QSettings().setValue(TEXT_SIZE, named)
        redraw()
        icons.repaint(window)
        # Three sentences on the home page are given the height their
        # words need, and nothing asks them again when the font changes.
        window.home_page.refit()
        screen.chose(text=named)

    def ask_about_resetting():
        """The question, and which of its three buttons was pressed.

        Three because there are three answers, not two: forget it all and
        carry on, forget it all and leave, or change nothing. The second is
        for somebody who wants the next launch to be a first run in every
        way -- the window included, which this one cannot be, since it is
        the window asking.

        Cancel is the default button: this cannot be undone.
        """
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(window)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(i18n.t("prefs.reset"))
        box.setText(i18n.t("prefs.reset_confirm"))
        # All three in the same role, because Qt lays buttons out by what
        # they mean rather than by the order they are added -- which put
        # the two that cannot be undone first and the way out of it last.
        # Least to most, left to right, so the pointer reaches Cancel first.
        role = QMessageBox.ButtonRole.ActionRole
        cancel = box.addButton(i18n.t("window.cancel"), role)
        here = box.addButton(i18n.t("prefs.reset_button"), role)
        away = box.addButton(i18n.t("prefs.reset_and_quit"), role)
        # Named by hand, since a button in this role is neither by itself:
        # Return and Escape both say no.
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton(), here, away

    def reset_everything() -> None:
        """Forget every preference, after asking, and draw the defaults.

        The question spells out what goes rather than leaving it to the word
        "settings": a plugin's own section is in that file too, so an address
        or a key it kept goes with the rest, and none of it comes back.
        """
        chosen, here, away = ask_about_resetting()
        if chosen not in (here, away):
            return
        forget_settings(window)
        if chosen is away:
            # Out without the window writing down how large it was, which
            # `window.quit` would: the next launch is to be a first run, and
            # a first run opens at the size Podlibre asks for.
            log.say("settings forgotten, leaving", source="settings")
            QApplication.quit()
            return
        # A first run again, drawn here rather than at the next launch: what
        # is on screen came from what has just been forgotten.
        use_theme(default_theme(themes), remember=False)
        use_language(i18n.DEFAULT, remember=False)
        use_text_size(DEFAULT_TEXT_SIZE, remember=False)
        # How large the window is was remembered too, and a window left at
        # the size it was says the reset did not take.
        window.default_size()
        window.home_page.note_change()      # it has no podcasts to draw now
        window.refresh_sidebar()
        window.restore_layout()
        # Where a first run lands, and where this one has just said it
        # opens. Not remembered: the file is empty, and the page somebody
        # is on by way of a reset is not a page they chose.
        window.show_page("home", remember=False)
        screen.chose(start=where_to_open())
        log.say(f"settings forgotten; window at "
                f"{window.width()}x{window.height()}", source="settings")
        # The window is in use again, so what it does from here is worth
        # keeping: forgetting is what the reset did, not what it leaves
        # the window doing.
        window.remember_what_happens_next()
        # Last, so it is said in the language the reset went back to.
        window.set_status(i18n.t("prefs.reset_done"))

    screen.theme_chosen.connect(use_theme)
    screen.language_chosen.connect(use_language)
    screen.start_chosen.connect(use_start)
    screen.text_chosen.connect(use_text_size)
    screen.reset_asked.connect(reset_everything)


def attach_show(window: MainWindow, show) -> None:
    """Tell the window which show is open, so it can search and list it.

    Callables rather than the show itself: the palette asks a question and gets
    episodes back, the sidebar asks for bookmarks, and neither learns what a
    show is or how to open one.
    """
    if show is not None:
        # Where it is as well as what it is called: a show is a folder, and
        # half of what goes wrong with one is about which folder it was.
        count = len(show.episodes())
        log.say(f"show: {show.title} ({count} episode"
                f"{'' if count == 1 else 's'}) at {show.directory}",
                source="show")
    # Which show is open, beside which episode is: anything acting on "this
    # podcast" -- editing its workflow, in the first instance -- needs it.
    window.current_show = show
    # A list of what is missing belongs to the podcast it was raised for, and
    # another podcast's empty fields are not this one's business.
    window.errors_page.set_missing([])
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
        window.may_run = None
        for command in ("episode.new", "episode.rename", "episode.delete",
                        "bookmark.add", "show.details", "episode.details"):
            window.registry.remove(command)
        window.refresh_sidebar()
        return

    # Here, because this is what runs for every show: a show opened after
    # launch had never heard of any plugin's fields, so the first plugin to
    # write one raised `no field 'publish_to' on show` at the user. It used
    # to be done only when the plugins were applied, which happens at launch
    # -- with whatever show was open then, usually none -- and on a switch.
    _register_new_fields(show, _declared_fields(window))

    def wire(signal, slot):
        signal.connect(slot)
        window._show_wiring.append((signal, slot))

    # Asked for when the page is opened, so the form shows what is in the show
    # now rather than what was there when it was last drawn -- and nothing is
    # drawn here, where neither page can be on screen.
    window.show_details_page.fields_from = lambda: (
        show.catalogue.for_target(F.SHOW), show.all_fields(F.SHOW, 1))
    window.episode_details_page.fields_from = lambda: (
        show.catalogue.for_target(F.EPISODE),
        show.all_fields(F.EPISODE, window.current_episode)
        if window.current_episode is not None else {})
    wire(window.show_details_page.edited,
         lambda key, value: save_detail(window, show, F.SHOW, 1, key, value))
    wire(window.episode_details_page.edited,
         lambda key, value: save_detail(window, show, F.EPISODE,
                                        window.current_episode, key, value))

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
    # Up out of an episode: the podcast's own workflow has to be read from the
    # show, which is the one thing the window cannot do for itself.
    wire(window.up_requested, lambda: draw_the_show(window, show))
    # The step you have open is the one state the workflow cannot read from
    # the show file, so changing page is a reason to draw it again.
    wire(window.page_opened, lambda _key: redraw_workflow(window, show))
    wire(window.folder_requested, lambda: reveal_folder(window, show))

    # What a feed cannot be published without, in the drawer at the foot of
    # the window, and the way back to publishing once it is all there.
    errors = window.errors_page
    refused = {}

    def refuse(step: str) -> bool:
        """Whether *step* has to wait for the podcast to be filled in."""
        activity = W.registry(window.plugin_activities()).get(step)
        if activity is None or activity.phase != PUBLISHING:
            return False
        entries = missing_before_publishing(show)
        if not entries:
            return False
        refused["step"] = step
        window.set_status(i18n.t("missing.blocked", count=len(entries)))
        errors.set_missing(entries)
        window.open_panel("errors")
        return True

    def filled_in() -> None:
        """Nothing is missing any more: back to what was refused."""
        # The sentence about what was empty is no longer true, and a status
        # line left saying it is a line about the past.
        window.set_status(i18n.t("missing.ready"))
        step = refused.pop("step", None)
        if step is None:
            return
        # The drawer was opened to say what was missing; nothing is, so it
        # has done its job and the work gets the room back.
        if window.panel.current() == "errors":
            window.close_panel()
        window.open_activity(step)

    window.may_run = lambda step: not refuse(step)
    wire(errors.chosen, lambda token: go_to_field(window, show, token))
    wire(errors.satisfied, filled_in)

    for command in ("episode.new", "episode.rename", "episode.delete",
                    "bookmark.add", "show.details", "episode.details"):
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
        "show.details", i18n.t("show_details.title"),
        lambda: window.show_page("show_details"), where="Podlibre",
        keywords=("show", "details", "metadata", "fields"))
    window.registry.register(
        "episode.details", i18n.t("episode_details.title"),
        lambda: window.show_page("episode_details"), where="Podlibre",
        keywords=("episode", "details", "metadata", "fields"))
    window.registry.register(
        "bookmark.add", i18n.t("command.bookmark_here"),
        window.bookmark_requested.emit, shortcut="Ctrl+D",
        where="Podlibre", keywords=("bookmark", "mark", "remember"))
    window.refresh_sidebar()
    # A show arriving is the show changing, as far as a plugin is concerned:
    # its page was built before any show was open and says so until it is
    # told otherwise. The publisher said "Open a podcast first" over an open
    # podcast, and only an episode being opened ever put it right.
    window.emit_event("show_changed", {"source": None})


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

    It asked for a title first and would not make the episode until it had an
    answer. That is the wrong order: the title is the last thing a podcaster
    decides, usually after the recording exists, so the question stood between
    the user and the work with nothing useful to offer. The episode is created
    straight away under its number, and the title is an ordinary field edited
    whenever it is known -- in the metadata form, or by the rename command.
    """
    episode = show.add_episode(
        i18n.t("episode.numbered", number=len(show.episodes()) + 1))
    # The library has not changed -- the podcast was already in it -- but
    # what the home page says about it has: it now has an episode more, and
    # a new episode is the one thing somebody will certainly look for there.
    window.note_library_change()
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


def episode_number(show, episode_id: int) -> str:
    """What to call an episode by number: "Episode 3".

    The number the podcaster declared, falling back to where the episode
    comes in the show. The declared one is what the feed says and what the
    listener hears, so an episode numbered 12 in a folder holding three is
    Episode 12.
    """
    declared = show.field(F.EPISODE, episode_id, "episode_number")
    return i18n.t("episode.numbered",
                  number=declared or show.episode(episode_id).position)


def add_bookmark(window: MainWindow, show) -> None:
    """Bookmark the episode on screen, from the palette or Ctrl+D."""
    episode_id = window.current_episode
    if episode_id is None:
        window.set_status(i18n.t("bookmark.needs_episode"))
        return
    from PySide6.QtWidgets import QInputDialog

    label, said_yes = QInputDialog.getText(
        window, i18n.t("bookmark.title"), i18n.t("bookmark.prompt"),
        text=window.where_you_are(episode_number(show, episode_id)))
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


#: The phase a step is in when it puts the podcast in front of listeners.
#: Steps in it are the ones a half-filled podcast is refused for; every other
#: step is work on the way there, and a workflow that would not let you edit
#: audio until the feed was valid would have the dependency backwards.
PUBLISHING = "publish"


def missing_before_publishing(show) -> list:
    """Every required field with nothing in it, as ``[(token, label), …]``.

    The podcast's own fields first, then those of each episode that has
    something recorded: a directory refuses a feed over either, and an
    episode with no audio is not in the feed to be refused for.

    A token is ``(target, id, key)`` -- what :func:`go_to_field` needs to
    put the cursor in it.
    """
    if show is None:
        return []
    entries = [((F.SHOW, 1, definition.key),
                f"{show.title}  ·  {label_for(definition)}")
               for definition in in_declared_order(
                   show.missing_required(F.SHOW))]
    for episode in show.episodes():
        if not show.clips(episode.id):
            continue
        entries += [((F.EPISODE, episode.id, definition.key),
                     f"{episode.title}  ·  {label_for(definition)}")
                    for definition in in_declared_order(
                        show.missing_required(F.EPISODE, episode.id))]
    return entries


def go_to_field(window: MainWindow, show, token) -> None:
    """Go to the field a token names, and put the cursor in it."""
    target, target_id, key = token
    if target == F.EPISODE and window.current_episode != target_id:
        # The episode form shows whichever episode is open, so one has to be
        # opened before its field can be pointed at.
        draw_the_episode(window, show, target_id)
    window.focus_field(target, key)


def tell_what_is_missing(window: MainWindow, show) -> None:
    """Bring the list of what is missing up to date, if there is one.

    Called after every field written, which is what takes a row off the list
    the moment it is filled in, and ends it when the last one goes.
    """
    errors = getattr(window, "errors_page", None)
    if errors is not None and errors.waiting():
        errors.set_missing(missing_before_publishing(show))


def save_detail(window: MainWindow, show, target: str, target_id, key, value) -> None:
    """Write one edited field, and redraw what it may have changed.

    A step's completion is derived from the values -- `show_metadata` is done
    when the show has a description -- so the workflow has to be drawn again or
    the step the user has just satisfied goes on saying it is waiting.

    A value the field will not accept says so in the status line rather than
    being dropped: the editor shows what was typed, and silently keeping the
    old value would leave the two disagreeing.
    """
    if show is None or target_id is None:
        return
    try:
        show.set_field(target, target_id, key, value)
    except Exception as exc:                                # noqa: BLE001
        window.set_status(f"{key}: {exc}")
        return
    if target == F.EPISODE and window.current_episode is not None:
        draw_the_episode(window, show, window.current_episode, announce=False)
    else:
        show_ribbon(window, show)
    if target == F.SHOW and key == "image":
        # The cover is on the podcast's row in the sidebar, read from the
        # show file: without this the row goes on drawing the old picture
        # until something else happens to rebuild the column.
        window.refresh_sidebar()
    # What was missing may not be any more, and the list of it is on screen.
    tell_what_is_missing(window, show)


@contextmanager
def show_for_reading(window: MainWindow, path: str, current: bool):
    """The show at *path*, open, for something a glance cannot answer.

    Gives back ``None`` rather than opening a file an older Podlibre wrote
    -- *current* is the glance's word for whether this is one of those:
    opening migrates, and a page that lists podcasts must not rewrite them
    as a side effect of drawing itself.

    The show that is already open is handed straight back. A second
    connection to a file this process is writing to is a lock waiting to
    happen, and the open podcast is the likeliest card on the page.
    """
    if not current:
        yield None
        return
    here = window.current_show
    if here is not None and here.directory == path:
        yield here
        return
    show = Show.open(path, reading=True)
    try:
        yield show
    finally:
        show.close()


def home_contents(window: MainWindow, entries) -> tuple:
    """Everything the home page draws, from one walk of the show files.

    Gives back ``([a card per entry], (the episodes, newest first))``. The
    window cannot read a show file for itself -- the UI is kept clear of
    the model -- and this is where the two are introduced.

    One pass, because there used to be two: the cards asked for a podcast
    at a time and the episodes asked again, so every show was glanced
    twice, opened twice and traversed twice to draw one page. Which
    episodes make the wall is settled first, from the glances alone, so
    each show is opened once -- for its own card and for whichever of its
    episodes are on it.
    """
    entries = list(entries)
    glances = {entry.path: Show.glance(entry.path) for entry in entries}

    found = [(when, entry.path, episode_id, title)
             for entry in entries if glances[entry.path] is not None
             for episode_id, title, when in glances[entry.path].recent]
    # Newest first is the order they arrive in; what is pinned, and what
    # has been taken off the page, is the order they are shown in.
    found.sort(reverse=True)
    recents = window.recents
    chosen = (found[:HomeScreen.RECENT] if recents is None else
              recents.choose(found,
                             lambda one: recents_key(one[1], one[2]),
                             HomeScreen.RECENT))
    wanted: dict[str, list] = {}
    for _when, path, episode_id, title in chosen:
        wanted.setdefault(path, []).append((episode_id, title))

    # Built once for the whole page rather than once per card: it is the
    # same registry every time -- eighteen activities and a copy of
    # whatever the plugins declare.
    known = W.registry(window.plugin_activities())
    installed = window.installed_plugins()
    cards, episodes = [], {}
    for entry in entries:
        glance = glances[entry.path]
        if glance is None:
            cards.append(None)
            continue
        with show_for_reading(window, entry.path, glance.current) as show:
            def steps_of(episode_id, show=show):
                return (read_steps(window, show, known, installed, episode_id)
                        if show is not None and episode_id is not None else ())

            cards.append(HomeCard(
                description=glance.description, cover=glance.image,
                episodes=glance.episodes, latest=glance.latest,
                steps=steps_of(glance.latest_id),
                pinned=recents is not None and recents.is_pinned(entry.path)))
            for episode_id, title in wanted.get(entry.path, ()):
                episodes[(entry.path, episode_id)] = HomeEpisode(
                    title=title, show=glance.title or entry.name,
                    path=entry.path, cover=glance.image,
                    episode_id=episode_id, steps=steps_of(episode_id),
                    pinned=recents is not None
                    and recents.is_pinned(entry.path, episode_id))
    return cards, tuple(episodes[(path, episode_id)]
                        for _when, path, episode_id, _title in chosen
                        if (path, episode_id) in episodes)


def wire_the_home_page(window: MainWindow) -> None:
    """The pins and the crosses on the home page's cards.

    Each of them changes what the page should draw, so each of them draws
    it again: the page asks for its own contents and does not keep them.
    """
    def again() -> None:
        window.home_page.freshen()

    def pin_show(path: str, pinned: bool) -> None:
        window.recents.pin(path, pinned=pinned)
        again()

    def pin_episode(path: str, episode_id: int, pinned: bool) -> None:
        window.recents.pin(path, episode_id, pinned=pinned)
        again()

    def forget_the_show(path: str) -> None:
        window.recents.forget(path)
        again()

    def forget_the_episode(path: str, episode_id: int) -> None:
        window.recents.forget(path, episode_id)
        again()

    window.home_page.show_pinned.connect(pin_show)
    window.home_page.episode_pinned.connect(pin_episode)
    window.home_page.show_forgotten.connect(forget_the_show)
    window.home_page.episode_forgotten.connect(forget_the_episode)
    # The level the home page is at. Wired to the window rather than to a
    # podcast, because the strip is where making a first one is offered and a
    # first run has no podcast to hang the wiring from.
    window.page_opened.connect(
        lambda key: show_start_ribbon(window) if key == "home" else None)


def read_steps(window: MainWindow, show, known: dict, installed,
               episode_id: int) -> tuple:
    """``((state, step name, icon), …)`` for one episode, in the workflow's
    order.

    The same traversal the strip across the top is drawn from, so a card
    and the window agree about what is done. The registry and the installed
    plugins are handed in: they are the same for every card on a page, and
    building them per card built them a dozen times over.

    The steps nothing can serve are left out, which is where a card and the
    strip part company. The strip is a map and says so; a card is a glance
    at how far one podcast has got, and a row of marks for work this build
    cannot do at all answers a question nobody asked of it.
    """
    rows = [(activity, state) for activity, state in
            W.progress(show.workflow(offered=window.plugin_workflows()), known,
                       W.Context(show, episode_id,
                                 running=window.running_plugins),
                       installed)
            if state != W.STATE_NEEDS_PLUGIN]
    # The icon and the activity as well as the name: a card draws the whole
    # workflow as a row of marks, a step's own icon says which step it is,
    # and pressing one opens it.
    return tuple(Step(state, activity.display_title(i18n.t),
                      activity.display_icon, activity.id)
                 for activity, state in rows)


def open_show_at(window: MainWindow, path: str, episode_id: int) -> None:
    """Open a podcast at one of its episodes, as the home page asks.

    The podcast is opened the way it always is -- the sidebar, the strip
    and the plugins all have to be told -- and then the episode is, rather
    than whichever step of whichever episode came first.
    """
    open_show(window, path)
    if window.current_show is not None:
        open_episode(window, window.current_show, episode_id)


def open_show_at_step(window: MainWindow, path: str, activity: str) -> None:
    """Open a podcast and go straight to one of its steps.

    What a mark on a home page card does. The marks say where the work has
    got to, so the thing to do with one is the work it stands for.
    """
    open_show(window, path)
    if window.current_show is not None:
        window.open_activity(activity)


def open_episode_at_step(window: MainWindow, path: str, episode_id: int,
                         activity: str) -> None:
    """The same, for a mark on an episode's card."""
    open_show_at(window, path, episode_id)
    if window.current_show is not None:
        window.open_activity(activity)


def new_episode_in(window: MainWindow, path: str) -> None:
    """Start an episode in a podcast that is not open yet.

    What the plus on a home page card does. The podcast is opened the way
    it always is -- the sidebar, the strip and the plugins all have to be
    told -- and then the episode is made in it, because `new_episode` works
    on the podcast that is open and from the home page none is.
    """
    open_show(window, path)
    if window.current_show is not None:
        new_episode(window, window.current_show)


def open_show(window: MainWindow, path: str) -> None:
    """Open a show from the library and show its first episode's workflow."""
    try:
        show = Show.open(path)
    except Exception as exc:                                # noqa: BLE001
        window.set_status(f"{os.path.basename(path)}: {exc}")
        return
    # Asking for a podcast is the clearest statement there is that it
    # belongs on the home page, so it goes back on it and to the front.
    if window.recents is not None:
        window.recents.opened(path)
    window.library.add(path)
    window.refresh_sidebar()
    attach_show(window, show)
    open_the_show(window, show)



def load_plugins(window: MainWindow, show, extra=(),
                 state: str | None = None) -> None:
    """Find every plugin, register it with pluggy, and give it a page.

    The user's plugin directory is read after the bundled one so that a plugin
    whose directory name matches a shipped one replaces it -- the supported way
    to swap out stock behaviour without patching the application.

    A plugin that will not import is reported and skipped. A missing optional
    dependency should cost one feature, not Podlibre.

    Only the once-only work lives here; what the plugins contribute is put on
    screen by `apply_plugins`, which runs again on every switch.
    """
    window.settings = Settings(
        state or os.path.join(state_dir(), "settings.json"))
    window.plugins = loader.Plugins(
        [paths.PLUGINS, user_plugins_dir(), *extra], settings=window.settings)
    # The window dispatches events, so it holds the bus the plugins are on.
    window.plugin_manager = window.plugins.manager
    window.plugins.load(window)
    # Why a step cannot be opened. Injected rather than worked out in the
    # widget, which would mean a widget reading what is installed.
    window.top_bar.explain_block = lambda step: why_blocked(window, step)
    window.workflow_page.explain_block = window.top_bar.explain_block
    window.explain_block = window.top_bar.explain_block

    if window.plugins_page is not None:
        window.plugins_page.switched.connect(
            lambda plugin_id, on: switch_plugin(
                window, window.current_show, plugin_id, on))
        window.plugins_page.zip_wanted.connect(
            lambda: ask_for_a_plugin(window, archive=True))
        window.plugins_page.folder_wanted.connect(
            lambda: ask_for_a_plugin(window, archive=False))
        window.plugins_page.remove_wanted.connect(
            lambda plugin_id: remove_plugin(window, plugin_id))
        # Handed a way to ask rather than a list, so the rows are built when
        # the screen is opened. Describing a plugin that is switched off means
        # importing it, and a user who switched one off should not pay its
        # import cost on every launch.
        window.plugins_page.rows_from = lambda: plugin_rows(window)

    apply_plugins(window, show)


def why_blocked(window: MainWindow, step: str) -> str:
    """What is in the way of a step nothing installed serves.

    Which plugin a step waits for is read from the choice `settings` keeps --
    deliberately kept when a plugin is switched off, so the answer survives
    switching one off. The alternative is reading the plugin's own class for
    its name, which imports it: the cost the Plugins screen defers until it
    is opened, and not one to pay on every launch for a tooltip.

    The plugin's id rather than its name, for the same reason.
    """
    plugins = getattr(window, "plugins", None)
    held = (plugins.settings.holder(step)
            if plugins is not None and plugins.settings is not None else None)
    # Held and installed means switched off; held and gone means uninstalled,
    # which from here is the same as never having had it.
    if held and plugins is not None and held in plugins.found():
        return i18n.t("workflow.plugin_off", plugin=W.readable(held))
    return i18n.t("workflow.plugin_none")


def apply_plugins(window: MainWindow, show, redraw: bool = False) -> None:
    """Put what the loaded plugins contribute on screen.

    The same path at startup and after every switch. It was two copies, and
    they had already drifted: one mounted pages unguarded, the other read the
    failure list back out of the Plugins screen because nothing owned it.

    Everything is asked of the plugins again rather than remembered, so there
    is no second record of what is installed to fall out of step with the first.
    """
    manager = window.plugins.manager
    activities = [a for declared in manager.hook.podlibre_activities()
                  for a in (declared or [])]
    # Again here, for the plugin switched on while a show is open: it was not
    # loaded when the show was attached, so the show has not heard of it.
    _register_new_fields(show, _declared_fields(window))

    names = {}
    for plugin_id, instances in window.plugins.loaded.items():
        if not instances:
            continue
        title = _plugin_title(getattr(instances[0], "name", ""), plugin_id)
        names[plugin_id] = title
        for instance in instances:
            page = getattr(instance, "page", None)
            if page is not None and plugin_id not in window.pages:
                window.mount_page(plugin_id, page)
                window.registry.register(
                    f"{plugin_id}.open", title,
                    lambda key=plugin_id: window.show_page(key), where=title)

    # Ordered once, here, and handed on ordered: every later reader runs it
    # through `W.registry` again, and they must all land on the same winner.
    activities = _winner_last(window, activities)
    serving = _serving(window, activities)
    # Written down as well as held in the window, so that a step whose plugin
    # is later switched off can still name what it is waiting for -- see
    # `why_blocked`. Only where nothing is recorded yet: the user's choice
    # between two plugins is made by switching one on, not by launching.
    window.settings.set_holders(serving, only_new=True)
    window.remember_activities(serving, activities)
    window.remember_workflows([w for declared in manager.hook.podlibre_workflows()
                               for w in (declared or [])])
    if window.tasks_page is not None:
        window.tasks_page.owner_names = names
    if window.plugins_page is not None:
        window.plugins_page.set_failures(window.plugins.failures)
        window.plugins_page.catch_up()
    # And in the drawer's Errors tab, where everything that is wrong is.
    window.errors_page.set_failures(window.plugins.failures)
    # Whether anything can answer a question typed into the Prompt. Asked of
    # the manager rather than remembered, so switching a plugin on or off is
    # all it takes.
    window.ask_the_assistant = (
        (lambda question: window.plugins.manager.hook.podlibre_answer(
            question=question))
        if window.plugins.manager.hook.podlibre_answer.get_hookimpls() else None)

    if redraw and show is not None:
        # The workflow is drawn from what can serve it, so it has to be redrawn:
        # a step that just lost its plugin goes back to "needs a plugin".
        # Drawn, not opened: opening lands on the episode's first step, and
        # whoever switched a plugin is on the Plugins screen.
        if window.current_episode is not None:
            draw_the_episode(window, show, window.current_episode,
                             announce=False)
        else:
            show_ribbon(window, show)


def ask_for_a_plugin(window: MainWindow, *, archive: bool) -> None:
    """Choose a plugin to install: a zip file, or the folder itself.

    On the thread that draws, because a file chooser is a window. Nothing
    else happens here: what a plugin is and where it goes belongs to
    :func:`add_plugin`.
    """
    from PySide6.QtWidgets import QFileDialog

    home = os.path.expanduser("~")
    if archive:
        chosen, _filter = QFileDialog.getOpenFileName(
            window, i18n.t("plugins.choose_zip"), home,
            i18n.t("plugins.zip_filter"))
    else:
        chosen = QFileDialog.getExistingDirectory(
            window, i18n.t("plugins.choose_folder"), home)
    if chosen:
        add_plugin(window, chosen)


def add_plugin(window: MainWindow, source: str, *,
               replace: bool = False) -> None:
    """Install the plugin at *source*, and switch it on where it stands.

    Switched on because installing one is asking for it: a plugin that
    arrives switched off looks like one that did not arrive. It is loaded
    here and now for the same reason, and a plugin that will not import says
    so on the screen the user is already looking at rather than at the next
    launch.

    Replacing one of the same name is asked about rather than decided. It is
    how a plugin is updated and how a shipped one is taken over -- and also
    how somebody loses the one they had.
    """
    from PySide6.QtWidgets import QMessageBox

    try:
        plugin_id = loader.install(source, user_plugins_dir(), replace=replace)
    except loader.AlreadyInstalled as known:
        answer = QMessageBox.question(
            window, i18n.t("plugins.add"),
            i18n.t("plugins.replace", name=known.plugin_id),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            add_plugin(window, source, replace=True)
        return
    except loader.InstallError as exc:
        # Loudly: the user chose this file a moment ago, so "nothing
        # happened" is the one answer that tells them nothing.
        log.say(f"{source}: {exc}", level=log.ERROR, source="plugins")
        QMessageBox.warning(window, i18n.t("plugins.not_a_plugin"), str(exc))
        return

    log.say(f"installed {plugin_id} from {source}", source="plugins")
    # A plugin already running has to be put down before the new copy can
    # run: switching it off unregisters it, drops its page and forgets its
    # modules, and switching it on reads the files that have just landed.
    if window.plugins.instances(plugin_id):
        switch_plugin(window, window.current_show, plugin_id, False)
    switch_plugin(window, window.current_show, plugin_id, True)
    # Whether it ran, rather than whether it is there: a folder that copied
    # perfectly and raises on import is installed and useless, and the card
    # below says why.
    ran = bool(window.plugins.instances(plugin_id))
    window.set_status(i18n.t("plugins.added" if ran else "plugins.added_broken",
                             name=plugin_id))


def remove_plugin(window: MainWindow, plugin_id: str) -> None:
    """Uninstall a plugin the user installed, after asking.

    Switched off first, so it stops hearing events and drops its page before
    its files go, and then forgotten in the settings: an `enabled: false`
    left behind would switch the same plugin off again if it were ever
    reinstalled, with nothing on screen to say why.
    """
    from PySide6.QtWidgets import QMessageBox

    answer = QMessageBox.question(
        window, i18n.t("plugins.remove"),
        i18n.t("plugins.remove_confirm", name=plugin_id),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel)
    if answer != QMessageBox.StandardButton.Yes:
        return

    switch_plugin(window, window.current_show, plugin_id, False)
    try:
        loader.uninstall(plugin_id, user_plugins_dir())
    except loader.InstallError as exc:
        log.say(f"{plugin_id}: {exc}", level=log.ERROR, source="plugins")
        QMessageBox.warning(window, i18n.t("plugins.not_removed"), str(exc))
        return
    window.settings.forget_plugin(plugin_id)
    log.say(f"removed {plugin_id}", source="plugins")
    # Again, because the rows were asked for while the folder was still
    # there: switching it off is what put the card back on the screen.
    apply_plugins(window, window.current_show, redraw=True)
    window.set_status(i18n.t("plugins.removed", name=plugin_id))


def switch_plugin(window, show, plugin_id: str, on: bool) -> None:
    """Switch a plugin on or off now, rather than at the next launch.

    Switching off unregisters it so it stops hearing events, drops its page and
    its command, and redraws the workflow -- its steps go back to reading
    "needs a plugin", which is the truth again. Switching on loads it there and
    then.

    A plugin already loaded is not re-imported: Python would hand back the same
    module, and a second instance would hear every event twice.
    """
    if not on:
        window.plugins.disable(plugin_id)
        window.drop_page(plugin_id)
        window.registry.remove(f"{plugin_id}.open")
    else:
        fresh = window.plugins.enable(plugin_id, window)
        if fresh:
            _take_contested_steps(window, plugin_id, fresh)
            _catch_up(window, show, fresh)

    apply_plugins(window, show, redraw=True)


def _take_contested_steps(window, plugin_id: str, instances) -> None:
    """Record that this plugin serves the steps it declares, from now on.

    Switching a plugin on is the whole of the gesture for choosing between two
    that serve the same step, so it is the moment to write the choice down.
    Asked through the hook rather than read off `steps`, because a plugin
    written on the raw hooks has no such attribute.
    """
    serves = []
    for instance in instances:
        declared = getattr(instance, "podlibre_activities", None)
        if declared is None:
            continue
        serves.extend(activity.id for activity in declared() or ())
    # One write, not one per step: saving the settings file is a write, a
    # flush and a rename, and a plugin declaring four steps did it four times
    # on the thread that draws.
    window.settings.set_holders({step: plugin_id for step in serves})


def _catch_up(window, show, instances) -> None:
    """Tell a just-switched-on plugin what it missed.

    It was not loaded when the episode was opened, so it never heard which one
    is open -- and a plugin that does not know that cannot do anything with it.
    Aimed at these instances alone: the others have known all along.
    """
    if show is None or window.current_episode is None:
        return
    try:
        episode = show.episode(window.current_episode)
    except Exception as exc:                                # noqa: BLE001
        window.set_status(str(exc))
        return
    window.emit_event("current_info",
                      dict(show.all_fields(F.EPISODE, episode.id),
                           id=episode.id, title=episode.title),
                      only=instances)


def plugin_rows(window) -> list:
    """One row per plugin found, loaded or not.

    Everything found, not everything loaded: a plugin switched off must still
    be listed and still described, or there is nowhere to switch it back on and
    nothing to decide from.
    """
    found = window.plugins.found()
    rows = [_row_for(window, plugin_id, directory)
            for plugin_id, directory in sorted(found.items())]
    return _say_what_is_needed(_say_who_serves(window, rows))


def _say_what_is_needed(rows) -> list:
    """Say what each plugin waits for, and which plugin provides it.

    Plugins never import one another, so the only dependency one can have on
    another is this: a field one declares and another's step requires. It is
    also the commonest way for a plugin to look broken when it is merely
    alone -- the four audio filters sat at "not ready" for a whole milestone
    because nothing defined `audio_file`, and nothing on this screen said so.

    Read from the classes rather than from the loaded instances, so a plugin
    that is switched off still counts as the one that would provide a field.
    "Switch that one on" is the answer in that case, and the card says it.
    """
    gives = {key: (row["name"], row.get("enabled", True))
             for row in rows for key in row.get("fields", ())}
    for row in rows:
        needs = []
        for key in row.get("requires", ()):
            name, enabled = gives.get(key, ("", False))
            if not name:
                needs.append(i18n.t("plugins.needs_nobody", field=key))
            elif enabled:
                needs.append(i18n.t("plugins.needs_from", field=key,
                                    plugin=name))
            else:
                needs.append(i18n.t("plugins.needs_off", field=key,
                                    plugin=name))
        row["needs"] = needs
    return rows


def _say_who_serves(window, rows) -> list:
    """Name the plugin serving each step that more than one plugin offers.

    Two plugins for one step is the supported way to replace one, and which of
    them is live is then the only thing this screen is being read for -- and the
    one thing it could not say: both cards read "provides Transcribe" and
    neither said which was serving it.

    Said on every card that offers the step, whether it is the one serving it
    or not. A line that appeared only on the card that lost would change that
    card's height as the user switched it, which sends everything below it up
    the screen, under the pointer that has just clicked.
    """
    offers = Counter(step for row in rows for step in row["step_ids"])
    names = {row["id"]: row["name"] for row in rows}
    for row in rows:
        said = []
        for step, title in zip(row["step_ids"], row["steps"]):
            if offers[step] < 2:
                continue
            holder = names.get(window.plugin_for(step))
            said.append(i18n.t("plugins.contested", step=title, plugin=holder)
                        if holder else
                        i18n.t("plugins.contested_off", step=title))
        row["contested"] = said
    return rows


def _winner_last(window, activities) -> list:
    """The activities ordered so that the one that should win comes last.

    `W.registry` keeps the last declaration of a step, so this is where a
    contested one is decided. Two things decide it, in this order:

    1. **what the user chose**, which is the plugin they switched on -- read
       back from the settings, so it survives a relaunch;
    2. failing that, the order the plugins loaded in.

    Arrival alone was the rule and it only held for the length of a session:
    the next launch loads in discovery order, which is alphabetical, so a user
    who switched on the plugin they wanted found the other one serving the step
    again -- and nothing on screen to say why.
    """
    order = list(window.plugins.loaded)
    chosen = window.settings

    def rank(activity):
        for plugin_id in activity.provides:
            if plugin_id in order:
                return (1, chosen.holder(activity.id) == plugin_id,
                        order.index(plugin_id))
        return (0, False, 0)    # the shell's own, outranked by any plugin

    return sorted(activities, key=rank)


def _serving(window, activities) -> dict:
    """``{step id: the plugin that serves it}``, from the resolved workflow.

    Resolved **once**, by `W.registry`, and read back from the activity it
    chose. Two plugins may declare the same step -- that is the supported way
    to replace one -- and this used to be worked out twice over two different
    orderings: the workflow kept the last activity declared, while this kept
    the last plugin loaded. With two transcription plugins installed they
    disagreed, so the step opened one plugin's page while the workflow
    believed the other served it, decided the believed one was not installed,
    and drew the step as "needs a plugin" with a working page behind it.

    Installing a second plugin for a step must not break the first. One
    resolution, read in one direction, is what makes that true.
    """
    known = W.registry(activities)
    serving = {}
    for activity in known.values():
        for plugin_id in activity.provides:
            if window.plugins.loaded.get(plugin_id):
                serving[activity.id] = plugin_id
                break
    return serving


def _declared_fields(window) -> list:
    """Every field the loaded plugins declare, or none before they load."""
    plugins = getattr(window, "plugins", None)
    if plugins is None:
        return []
    return [f for declared in plugins.manager.hook.podlibre_fields()
            for f in (declared or [])]


def _register_new_fields(show, declared) -> None:
    """Register only the definitions this show does not already have.

    A field another layer owns is left as it is, and the log says so.

    Registering writes to the show and bumps its `updated_at`, so doing it on
    every switch would rewrite identical rows and make a show look edited when
    nothing about it changed.
    """
    if show is None:
        return
    fresh = []
    for definition in declared:
        there = show.catalogue.get(definition.target, definition.key)
        if there is None:
            fresh.append(definition)
        elif there.owner != definition.owner:
            # Said rather than raised: the podcast still has to open.
            log.say(f"{definition.owner} declares {definition.key} on "
                    f"{definition.target}, which is {there.owner}'s field "
                    f"and cannot be redefined",
                    level=log.ERROR, source=definition.owner)
    if fresh:
        show.register_fields(fresh)


def _row_for(window, plugin_id: str, directory: str) -> dict:
    """One line of the Plugins screen, for a plugin loaded or not."""
    instances = window.plugins.instances(plugin_id)
    # A loaded plugin is read from the class already in hand; only one that is
    # switched off has to be imported to be described.
    said = (loader.from_class(type(instances[0])) if instances
            else loader.describe(plugin_id, directory))

    # Asked of a loaded plugin through the hook, which is the answer for any
    # shape -- a plugin written on the raw hooks has no `uses` class attribute.
    uses = _uses_of(instances) if instances else [
        name for name in hookspecs.USES if name in said.get("uses", ())]

    return dict(said,
                id=plugin_id,
                name=_plugin_title(said.get("name", ""), plugin_id),
                enabled=window.plugins.is_enabled(plugin_id),
                # Where it lives decides whether it can be uninstalled: what
                # the user put there can go, what Podlibre ships cannot.
                removable=_is_the_users(directory),
                # Both, because the titles are what a user reads and the ids
                # are what two plugins share when they contest a step.
                step_ids=tuple(said.get("steps", ())),
                steps=_step_titles(directory, said.get("steps", ())),
                requires=tuple(said.get("requires", ())),
                uses=uses,
                problems=plugin.identity_problems(said) if said else [])


def _is_the_users(directory: str) -> bool:
    """Whether a plugin folder is one the user installed.

    By where it is rather than by how it got there: a folder copied in by
    hand before this had a button is as much theirs as one it installed.
    """
    mine = os.path.abspath(user_plugins_dir())
    return os.path.dirname(os.path.abspath(directory)) == mine


def _step_titles(directory: str, step_ids) -> list:
    """What a plugin calls its steps, read from its own catalogue.

    A plugin that ships no catalogue gets its step ids made readable rather
    than `activity.my_step.title`, which is what the catalogue hands back when
    it has no translation -- the same fallback `Activity.display_title` uses.
    """
    if not step_ids:
        return []
    catalogue = i18n.load(os.path.join(directory, plugin.LOCALES), i18n.DEFAULT)
    titles = []
    for step in step_ids:
        key = f"activity.{step}.title"
        said = catalogue.get(key)
        titles.append(W.readable(step) if said == key else said)
    return titles


def _uses_of(instances) -> list:
    """What a plugin says it does, keeping only words from the vocabulary.

    A claim, never a permission -- nothing here is enforced, and the screen
    that shows it says so. A word outside the vocabulary is dropped rather than
    shown, so one plugin cannot invent a reassuring phrase of its own.
    """
    said = []
    for instance in instances:
        declare = getattr(instance, "podlibre_uses", None)
        if declare is None:
            continue
        try:
            said.extend(declare() or ())
        except Exception as exc:                            # noqa: BLE001
            log.say(f"podlibre_uses: {exc}", level=log.ERROR,
                    source="plugins")
    return [name for name in hookspecs.USES if name in said]


def _plugin_title(name, plugin_id: str) -> str:
    """What to call it on screen: its own name, else its directory name."""
    return name if isinstance(name, str) and name else W.readable(plugin_id)


def user_plugins_dir() -> str:
    """Where a user's own plugins live, which may not exist."""
    return os.path.join(state_dir(), "plugins")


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
        elif argument in ("--plugin-dir", "--theme", "--language"):
            raise SystemExit(f"podlibre: {argument} needs a value\n\n{USAGE}")
        elif argument.startswith("-"):
            raise SystemExit(f"podlibre: no such option {argument}\n\n{USAGE}")
        else:
            options["show"] = os.path.abspath(argument)
    return options


def show_asked_for(path: str) -> Show:
    """The show named on the command line, open -- or a sentence saying why
    not, where a terminal is what is being read."""
    try:
        return Show.open(path)
    except (ShowError, sqlite3.Error) as exc:
        raise SystemExit(f"podlibre: {path}: {exc}") from exc


def session_facts(language: str, theme, library) -> list:
    """What every report needs and nobody is asked for, as log lines.

    Read here rather than in `log`, which keeps knowing nothing about Qt,
    the settings or the file system. The desktop is in it because of the
    week this was written: a cursor that would not stop spinning was a
    GNOME 50 behaviour under Wayland and nothing else, and the log of the
    session it happened in said neither.
    """
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion

    frozen = getattr(sys, "frozen", False)
    desktop = " ".join(part for part in
                       (os.environ.get("XDG_SESSION_TYPE", ""),
                        os.environ.get("XDG_CURRENT_DESKTOP", "")) if part)
    return [
        ("podlibre", f"{__version__} "
                     f"({'packaged' if frozen else 'from source'})"),
        ("python", platform.python_version()),
        ("qt", f"PySide6 {pyside_version} on Qt {qVersion()}"),
        ("system", platform.platform()),
        ("desktop", desktop or "unknown"),
        ("language", language),
        ("theme", theme.id),
        ("library", f"{len(library)} podcasts in {library.path}"),
    ]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Before anything else can have something to say. A windowed build has
    # no terminal behind it, so a warning from a library underneath -- the
    # audio stack, the toolkit -- went nowhere at all; now it is in the Log,
    # where somebody reporting a problem can hand it over.
    #
    # Down to INFO, because a plugin writing `logger.info` is saying
    # something about the work and deserves to be kept. Not DEBUG: that is
    # the level libraries narrate themselves at, and five hundred lines of
    # connection chatter would push out the one line that mattered.
    logging.getLogger().addHandler(log.LOG.handler())
    logging.getLogger().setLevel(logging.INFO)

    app = QApplication(sys.argv)
    app.setOrganizationName(ORGANISATION)
    app.setApplicationName(APPLICATION)
    app.setDesktopFileName(APP_ID)
    # The desktop's own icons where it has them, so a button looks like every
    # other application's. Falls back to the shapes drawn in `ui/icons.py`,
    # which is what Windows and macOS get.
    # Only the desktop's theme has to be named before the first icon is asked
    # for. PodcastFont registers itself the first time a podcasting icon is
    # wanted -- 4.6 ms of font and glyph-map parsing that a launch drawing none
    # of them should not pay.
    icons.use_desktop()
    # The window, the taskbar and the switcher. An SVG so it is drawn at
    # whatever size the desktop asks for rather than scaled from one bitmap.
    if os.path.exists(paths.ICON):
        app.setWindowIcon(QIcon(paths.ICON))

    options = parse_arguments(argv)
    if options.get("help"):
        print(USAGE)
        return 0

    # Asked for, then the environment, then what was chosen last time, then
    # the default. A name on the command line is for this run only, so it is
    # read ahead of the remembered choice and does not overwrite it.
    language = (options["language"] or os.environ.get("PODLIBRE_LANGUAGE")
                or chosen_language() or i18n.DEFAULT)
    i18n.set_language(paths.LOCALES, language)
    points = theming.point_size(text_size())
    _use_interface_font(app, points)
    themes = theming.discover(paths.THEMES)
    chosen = themes.get(options["theme"]
                        or os.environ.get("PODLIBRE_THEME")
                        or chosen_theme(themes)) or themes[
        default_theme(themes)]
    app.setStyleSheet(theming.stylesheet(chosen, points))
    theming.use(chosen)

    library = Library(os.path.join(state_dir(), "library.json"))
    log.begin(session_facts(language, chosen, library))

    tasks = TaskRegistry()
    # A podcast is recognised by its cover, and the sidebar is the one
    # listing that is always on screen. Glanced at rather than opened: a
    # column of names should not migrate a show file to draw itself.
    def cover_of(path: str) -> str:
        glance = Show.glance(path)
        return glance.image if glance is not None else ""

    window = MainWindow(library=library, tasks=tasks, find_cover=cover_of)
    # Whatever cannot ask `i18n` reads it here: the plugins, which keep their
    # own catalogues, and the notice, which is fetched in one language. It
    # used to be left at English, so a launch in French told them English.
    window.language = language
    # What the home page keeps, and in what order. Kept in the settings
    # rather than in the library, because it is about this person's window
    # and not about the podcasts: copying a show folder to another machine
    # should not carry somebody else's home page with it.
    window.recents = Recents()
    window.home_page.shows_from = lambda: window.recents.choose(
        library.all(), lambda entry: entry.path, HomeScreen.RECENT)
    # The sidebar's remove cross is painted, so its colour comes as a value.
    build_registry(window)
    # So the palette follows the language, which it never did: its entries were
    # built once, with their titles written in English.
    window.rebuild_commands = lambda: build_registry(window)

    show = None
    if options["show"]:
        show = show_asked_for(options["show"])
        library.add(options["show"])
        window.refresh_sidebar()

    # A podcast by name in the field, as well as the episodes of the one
    # that is open: with twenty of them the sidebar is a list to read and
    # the name is the thing somebody has in mind.
    window.palette.find_shows = lambda query: find_shows(library, query)
    window.palette.show_chosen.connect(lambda path: open_show(window, path))
    window.top_bar.workflow_chosen.connect(
        lambda scope, which: choose_workflow(window, scope, which))
    window.shows_page.opened.connect(lambda path: open_show(window, path))
    window.show_requested.connect(lambda path: open_show(window, path))
    window.show_forgotten.connect(lambda path: forget_show(window, path))
    # The window draws the cards from the library; what the library does not
    # know is what is in each show -- its picture, what it says it is, and
    # how far its latest episode has got -- all of which is in the show file.
    window.home_page.contents_from = (
        lambda entries: home_contents(window, entries))
    window.home_page.episode_chosen.connect(
        lambda path, which: open_show_at(window, path, which))
    window.home_page.episode_wanted.connect(
        lambda path: new_episode_in(window, path))
    window.home_page.show_step_chosen.connect(
        lambda path, which: open_show_at_step(window, path, which))
    window.home_page.episode_step_chosen.connect(
        lambda path, episode, which: open_episode_at_step(
            window, path, episode, which))
    wire_the_home_page(window)
    window.home_page.show_chosen.connect(lambda path: open_show(window, path))
    add_settings(app, window, themes, chosen.id)
    add_notice(window, window.language)
    add_workflow_editor(window, lambda: window.current_show)
    add_about(window)
    load_plugins(window, show, extra=options["plugin_dirs"])
    attach_show(window, show)
    # After the plugins, so the workflow knows which steps anything can serve.
    start_at(window, show)

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
