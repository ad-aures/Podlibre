"""
Themes: a dozen colours in a small file.

A theme is a palette, not a stylesheet. Someone who wants Podlibre in their own
colours writes the values below in a TOML file and drops it in a folder; the
stylesheet is generated from them. That is the whole of "creating themes must be
easy" — nobody should need to know what a ``QAbstractScrollArea`` is to make a
dark blue Podlibre.

Two ship: light and dark. Both follow GNOME's shape — flat surfaces, a quiet
header, one accent used sparingly — because that shape is familiar and because
restraint survives being themed badly by other people.

The stylesheet is built from the palette with plain string formatting, which
means the whole of Podlibre's appearance is one readable function rather than
thousands of lines of QSS nobody dares touch.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field

#: Every colour a theme must name. A file missing one is refused, with the
#: missing names listed — a half-defined theme produces unreadable text
#: somewhere nobody looks until a user complains.
TOKENS = (
    "window",        # the window's own background
    "surface",       # cards, lists, inputs
    "sunk",          # sidebar, table headers, anything recessed
    "header",        # the header bar
    "text",
    "text_dim",      # secondary text
    "text_faint",    # labels, placeholders
    "line",          # borders and separators
    "accent",
    "accent_text",   # text on the accent
    "accent_soft",   # the accent at low strength, for selection
    "ok",
    "warn",
    "crit",
)


class ThemeError(Exception):
    """A theme file that cannot be used."""


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    dark: bool = False
    colours: dict = field(default_factory=dict)

    def __getitem__(self, token: str) -> str:
        return self.colours[token]


def parse(text: str, theme_id: str) -> Theme:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ThemeError(f"{theme_id}: not valid TOML: {exc}") from exc

    info = raw.get("theme", {})
    colours = raw.get("colours") or raw.get("colors") or {}
    missing = [t for t in TOKENS if t not in colours]
    if missing:
        raise ThemeError(
            f"{theme_id}: missing colour(s) {', '.join(missing)}. "
            f"A theme names all {len(TOKENS)}.")
    unknown = sorted(set(colours) - set(TOKENS))
    if unknown:
        raise ThemeError(
            f"{theme_id}: {', '.join(unknown)} is not a colour Podlibre uses")

    return Theme(id=theme_id, name=info.get("name", theme_id),
                 dark=bool(info.get("dark", False)),
                 colours={t: str(colours[t]) for t in TOKENS})


def load(path: str) -> Theme:
    with open(path, "rb") as handle:
        text = handle.read().decode("utf-8")
    return parse(text, os.path.splitext(os.path.basename(path))[0])


def discover(*directories: str) -> dict[str, Theme]:
    """Every readable theme in *directories*, later ones winning.

    A broken theme is skipped rather than fatal: one bad file in a user's themes
    folder must not stop Podlibre starting.
    """
    found: dict[str, Theme] = {}
    problems: list[str] = []
    for directory in directories:
        if not directory or not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if not name.endswith(".toml") or name.startswith("_"):
                continue
            try:
                theme = load(os.path.join(directory, name))
            except (ThemeError, OSError) as exc:
                problems.append(str(exc))
                continue
            found[theme.id] = theme
    discover.problems = problems          # for the Preferences screen to show
    return found


discover.problems = []


def _mix(top: str, bottom: str, amount: float) -> str:
    """*amount* of *top* over *bottom*, as hex.

    Lets a theme name a dozen colours and still get the quiet backgrounds a pill
    needs. Asking a theme author for ok_soft, warn_soft and crit_soft as well
    would be three more chances to pick something unreadable.
    """
    def parts(value: str) -> tuple[int, int, int]:
        value = value.lstrip("#")
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))

    a, b = parts(top), parts(bottom)
    return "#" + "".join(f"{round(x * amount + y * (1 - amount)):02x}"
                         for x, y in zip(a, b))


#: The interface font, in order of preference. Cantarell is GNOME's, which is
#: the shape this follows; the rest are what to fall back to on a machine
#: without it. The application picks the first one installed, and the stylesheet
#: names them all, so the two cannot disagree.
FONT_NAMES = ("Cantarell", "Inter", "Adwaita Sans", "Noto Sans")
FONT_STACK = ", ".join('"%s"' % name for name in FONT_NAMES) + ", sans-serif"

#: What the interface font can be set to, in points, by the name the setting
#: holds. Named sizes rather than a number somebody types: 10 is what the rest
#: of the design is drawn against, and the others move every size in the sheet
#: with them rather than the body text alone.
TEXT_SIZES = {"small": 9.0, "normal": 10.0, "large": 12.0, "larger": 14.0}

#: The one the interface was drawn against.
BASE_SIZE = TEXT_SIZES["normal"]


def point_size(named: str) -> float:
    """The size that name stands for, or the default for one nobody knows."""
    return TEXT_SIZES.get(named, BASE_SIZE)


#: The theme currently applied. A stylesheet cannot reach a widget that paints
#: its own content -- the checkbox draws a rounded box and a tick with a
#: painter, and needs colour values rather than CSS. Set by :func:`use`.
_in_force: Theme | None = None


def use(theme: Theme) -> None:
    """Remember which theme is applied, for widgets that paint themselves."""
    global _in_force
    _in_force = theme


def in_force() -> Theme:
    """The applied theme, or the first shipped one if nothing applied yet."""
    if _in_force is not None:
        return _in_force
    from .. import paths
    shipped = discover(paths.THEMES)
    return shipped.get("light") or next(iter(shipped.values()))


#: What `palette` has already worked out, by the colours it worked from.
#: Every mark on screen is painted in a colour this hands back -- a home
#: page full of cards asks a hundred times for one drawing of it -- and the
#: answer is six blends over a copied dictionary every time.
_PALETTES: dict = {}


def palette(theme: Theme) -> dict:
    """The theme's own colours and the ones derived from them, worked out
    once per set of colours."""
    asked = tuple(sorted(theme.colours.items()))
    if asked not in _PALETTES:
        _PALETTES[asked] = _palette(theme)
    return _PALETTES[asked]


def _palette(theme: Theme) -> dict:
    """A theme's colours, and the ones worked out from them.

    Derived rather than named, so a theme file stays fourteen lines: a quiet
    ground under each state, a separator that does not cut a card in half,
    and the pink a step is drawn in while it is being filled in -- half the
    red of something happening over the accent the work is done in, which
    lands on a pink in a light theme and in a dark one without either having
    to say so.

    One function rather than a few lines inside `stylesheet`, because the
    sheet is not the only thing that asks: an icon is painted in a colour
    too, and `icons.ink` could not ask for one the sheet alone knew about.
    """
    c = dict(theme.colours)
    surface = c["surface"]
    c["focus"] = _mix(c["crit"], c["accent"], 0.5)
    c["ok_soft"] = _mix(c["ok"], surface, 0.16)
    c["warn_soft"] = _mix(c["warn"], surface, 0.16)
    c["crit_soft"] = _mix(c["crit"], surface, 0.16)
    c["focus_soft"] = _mix(c["focus"], surface, 0.16)
    c["hairline"] = _mix(c["line"], surface, 0.55)
    return c


def stylesheet(theme: Theme, base: float = BASE_SIZE) -> str:
    """The whole of Podlibre's appearance, from a dozen colours.

    *base* is the interface font's size in points. Every size in the
    sheet is a multiple of it, so the setting moves the whole interface:
    a reader who needs larger text needs the headings and the quiet lines
    larger too, not a body font that has caught up with its own captions.
    """
    # A copy: `palette` hands back the one it keeps, and the font is this
    # function's own business rather than part of the theme.
    c = dict(palette(theme))
    c["font"] = FONT_STACK
    # Rounded to a tenth of a point: Qt takes a fraction, and a sheet
    # full of 13.600000000000001pt is a sheet nobody can read.
    for name, ratio in (("pt", 1.0), ("pt_small", 0.9),
                        ("pt_tiny", 0.8), ("pt_title", 1.7)):
        c[name] = f"{base * ratio:.1f}"
    return f"""
/* Generated from the {theme.name} palette. */
/* No background on bare QWidget: it would paint every anonymous container --
   the box behind a header's title, the holder of a row of buttons -- in a
   colour that belongs to the window, over whatever it sits on. Containers that
   need a background say so by name, below. */
QWidget {{
    color: {c['text']};
    font-family: {c['font']};
    font-size: {c['pt']}pt;
}}
QMainWindow, QDialog {{ background: {c['window']}; }}
#Content {{ background: {c['window']}; }}
/* Every plugin's page carries this name and asks for a styled background.
   With no rule naming one, such a widget paints its *palette's* ground --
   the desktop's, not the theme's -- so on the dark theme every plugin page
   came out light with the theme's light text on it, and unreadable. */
#EditorPage {{ background: {c['window']}; }}

/* --- header bar --- */
#HeaderBar {{
    background: {c['header']};
    border-bottom: 1px solid {c['line']};
}}
/* These hold a painted icon, not a word. The ordinary button padding would
   leave six pixels of usable width and clip the drawing. */
#HeaderBar QPushButton {{
    padding: 5px;
    min-width: 26px;
    border-radius: 8px;
}}
#HeaderTitle {{ font-weight: bold; }}
#HeaderSubtitle {{ color: {c['text_dim']}; font-size: {c['pt_small']}pt; }}

/* --- sidebar --- */
#Sidebar {{
    background: {c['sunk']};
    border-right: 1px solid {c['line']};
}}
#Sidebar QPushButton {{
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 7px 10px;
    text-align: left;
    color: {c['text']};
}}
#Sidebar QPushButton:hover {{ background: {c['surface']}; }}
/* "Nothing bookmarked", "No show yet", and a show whose folder has gone. They
   are statements, not things to click, and must not look like the rest. */
#Sidebar QPushButton:disabled {{
    color: {c['text_faint']};
    background: transparent;
}}

/* The remove button on a sidebar row. Its cross is painted, not typed, so
   only the backdrop is styled here. Quiet, so a list of shows does not read
   as a list of things to delete. */
#SidebarRemove {{ background: transparent; border: none; padding: 0; }}
#SidebarRemove:hover {{ background: {c['sunk']}; border-radius: 4px; }}
/* A chip states a fact and can be clicked to take it back; it is not a
   command, and should not look like one. */
#Chip, #ChipOff {{
    font-size: {c['pt_tiny']}pt;
    padding: 4px 11px;
    border-radius: 10px;
    background: {c['accent_soft']};
    border: 1px solid {c['accent']};
    color: {c['accent']};
}}
#Chip:hover {{ background: {c['accent']}; color: {c['accent_text']}; }}
#ChipOff {{
    background: transparent;
    border: 1px dashed {c['line']};
    color: {c['text_faint']};
}}

#Sidebar QPushButton:checked {{
    background: {c['accent']};
    color: {c['accent_text']};
}}
#SidebarHeading {{
    color: {c['text_faint']};
    font-size: {c['pt_tiny']}pt;
    font-weight: bold;
    padding: 10px 9px 3px 9px;
}}

/* --- content --- */
#ScreenTitle {{ font-size: {c['pt_title']}pt; font-weight: bold; }}
#WelcomeHint {{ color: {c['text_faint']}; font-size: {c['pt_small']}pt; }}
#ScreenSubtitle {{ color: {c['text_dim']}; }}

/* The workflow ribbon: a band under the header showing where this episode is.
   It needs its own ground and a line under it, or the chips read as stray
   pills floating over the page rather than as one strip. */
#WorkflowBar {{
    background: {c['sunk']};
    border-bottom: 1px solid {c['line']};
}}
/* The two controls on the strip -- the way up, and the workflow's own
   menu -- drawn as the steps beside them are. A bordered white box in a
   row of chips reads as the one thing on the strip that is not a step,
   which is exactly backwards: they are the two things on it that are. */
#BarToggle {{
    color: {c['text_dim']};
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 1px 6px;
}}
#BarToggle:hover {{ background: {c['sunk']}; color: {c['text']}; }}
/* Between the podcast's steps and the open episode's, on the one strip
   that carries both: two hairlines the height of the row, with air around
   them. It was a glyph set half again as large as the names around it,
   which is a lot of ink for a join, and it made the strip as tall as the
   punctuation.

   Drawn in the faint text colour rather than the line colour: a join that
   has to be looked for is not doing its job, and the lines a window is
   divided up with are quieter than anything that carries a meaning. */
#BarRule {{ background: {c['text_faint']}; }}
/* A card's own heading and the dim line under it: the plugin's name, then
   its id, which is what a bug report needs and a reader does not. */
#CardTitle {{ font-weight: bold; }}
#CardSubtitle {{ color: {c['text_faint']}; font-size: {c['pt_small']}pt; }}
/* A quiet heading over a group of rows: the workflow's phases, and the kinds
   of trouble in the Errors tab. The same shape because they do the same job --
   naming what the rows under them are -- and a second size of small bold grey
   heading would be a difference that means nothing. */
#PhaseHeading, #TroubleHeading {{
    color: {c['text_faint']};
    font-size: {c['pt_tiny']}pt;
    font-weight: bold;
}}
#Card, QListWidget, QTreeWidget {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 12px;
    padding: 2px;
}}
QListWidget::item {{
    padding: 0;
    border: none;
    border-radius: 7px;
    color: {c['text']};
}}
/* The separator belongs to the row, not to every item: a border on each item
   draws one under the last row too, doubling up with the card's own edge.
   Qt's stylesheet has no :last-child, so the row says which it is. */
#Row {{ border-bottom: 1px solid {c['hairline']}; }}
#RowLast {{ border: none; }}
QListWidget::item:selected {{
    background: {c['accent_soft']};
    color: {c['text']};
}}
QListWidget::item:hover {{ background: {c['accent_soft']}; }}
QListWidget::item:disabled {{ color: {c['text_faint']}; }}

/* --- buttons --- */
QPushButton {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 8px;
    padding: 6px 14px;
    color: {c['text']};
}}
QPushButton:hover {{ border-color: {c['accent']}; background: {c['accent_soft']}; }}
QPushButton:pressed {{ background: {c['sunk']}; }}
QPushButton:disabled {{ color: {c['text_faint']}; }}
QPushButton[variant="primary"] {{
    background: {c['accent']};
    color: {c['accent_text']};
    border-color: {c['accent']};
}}
/* Without this a disabled primary button keeps its accent and reads as the
   thing to press. */
QPushButton[variant="primary"]:disabled {{
    background: {c['sunk']};
    color: {c['text_faint']};
    border-color: {c['line']};
}}
QPushButton[variant="flat"] {{ background: transparent; border-color: transparent; }}
QPushButton[variant="flat"]:hover {{ background: {c['surface']}; border-color: {c['line']}; }}

/* --- inputs --- */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox,
QDateEdit {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 7px;
    padding: 6px 9px;
    selection-background-color: {c['accent']};
    selection-color: {c['accent_text']};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus,
QDateEdit:focus {{ border-color: {c['accent']}; }}
QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {c['text_faint']}; }}
/* A text box left unstyled keeps the platform's own white, which in the dark
   theme is a white panel with grey-on-white text in it. */
QPlainTextEdit {{ color: {c['text']}; }}
/* A value that is read rather than typed: an episode's length, which is a
   fact about its audio and not an opinion. No box and no border, because a
   box is an invitation to type into it. The padding is the boxes' own, so
   the value sits on the same line as every other field's. */
#FieldFixed {{ color: {c['text_dim']}; padding: 6px 1px; }}
/* The mark on a field a feed is not valid without. Red from the palette
   rather than a literal, so a theme chooses its own red -- and bold, because
   an asterisk at label size is three pixels of colour otherwise. */
#RequiredMark {{ color: {c['crit']}; font-weight: bold; }}
/* A tag: one of a fixed vocabulary, picked and sitting in the field it was
   picked in. The accent's soft ground, because a tag is something you chose
   rather than something that happened. */
#Tag {{
    background: {c['accent_soft']};
    border: 1px solid {c['accent']};
    border-radius: 10px;
}}
#TagWord {{
    color: {c['accent']};
    font-size: {c['pt_small']}pt;
    background: transparent;
}}
#TagRemove {{ background: transparent; border: none; padding: 0; }}
#TagRemove:hover {{ background: {c['surface']}; border-radius: 6px; }}

/* --- what drops down ---
   The hamburger, the history, the workflow's own list, the context menu on
   a text box, and the list a choice field opens. Left alone, Qt draws every
   one of them from the palette the application was started with, which is
   the desktop's and light whatever the theme says: the dark theme dropped a
   white box with its own pale text on it. Drawn here as a small card,
   because that is what a menu is -- one surface over the page, with rows on
   it that light up the way a list's rows do. */
QMenu {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 10px;
    padding: 5px;
}}
/* The room on the left is for the tick on a menu that has one -- the
   workflow list marks the one in use -- so that a menu with ticks and a menu
   without line their words up alike. */
QMenu::item {{
    padding: 6px 14px 6px 28px;
    border-radius: 6px;
    color: {c['text']};
}}
/* Qt calls the row under the pointer and the row the keyboard is on by the
   same name, so this one line is the whole of how a menu says "this one". */
QMenu::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
QMenu::item:disabled {{ color: {c['text_faint']}; }}
QMenu::separator {{
    height: 1px;
    background: {c['hairline']};
    margin: 5px 10px;
}}
/* A choice field drops a list rather than a menu. Left as a menu, a
   hundred and ten podcast categories are a column eight hundred pixels
   tall with a two-pixel arrow at each end to scroll it by; as a list it is
   a box of ten with the scrollbar Podlibre draws everywhere else. */
QComboBox {{ combobox-popup: 0; }}
QComboBox QAbstractItemView {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 8px;
    padding: 4px;
    /* The dotted rectangle Qt draws round the row the keyboard is on. The
       row is already filled with the accent; the dots only fray it. */
    outline: none;
}}
QComboBox QAbstractItemView::item {{
    padding: 5px 8px;
    border-radius: 6px;
    min-height: 20px;
}}
/* The value in force, which is what the list is opened to find. The accent
   itself rather than the soft ground a menu row lights up with: this one
   says "this is the answer" rather than "this is where the pointer is". */
QComboBox QAbstractItemView::item:selected {{
    background: {c['accent']};
    color: {c['accent_text']};
}}
QComboBox QAbstractItemView::item:hover {{
    background: {c['accent_soft']};
    color: {c['text']};
}}

/* --- pills ---
   A word on a quiet ground: what a task is doing, what became of a plugin.
   Bare labels, so the shape is on the label itself. The workflow's own
   states are not these -- see the block below. */
#PillDone, #PillOngoing, #PillReady, #PillWaiting, #PillBlocked {{
    font-size: {c['pt_tiny']}pt;
    font-weight: bold;
    padding: 3px 10px;
    border-radius: 9px;
    border: 1px solid transparent;
}}
#PillDone {{ color: {c['ok']}; background: {c['ok_soft']}; }}
#PillOngoing {{ color: {c['accent_text']}; background: {c['accent']}; }}
#PillReady {{
    color: {c['text_faint']};
    background: {c['sunk']};
    border-color: {c['line']};
    font-weight: normal;
}}
#PillWaiting {{ color: {c['text_faint']}; background: transparent;
                border-color: {c['line']}; font-weight: normal; }}
#PillBlocked {{ color: {c['warn']}; background: {c['warn_soft']}; }}

/* --- the Prompt ---
   The one field in the middle of the header, in the shape a browser gives
   its address bar: a pill. The height is pinned here so that the radius
   can be exactly half of it, because Qt draws no rounding at all when the
   radius is more than half the box -- which is how a radius of 15 on a box
   28 high came out square. `min-height` is the contents; the box is that
   plus the padding and the border, so 22 + 8 + 2 = 32, and 16 is half. */
#Prompt {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 16px;
    min-height: 22px;
    max-height: 22px;
    padding: 4px 12px;
    color: {c['text']};
    selection-background-color: {c['accent_soft']};
    selection-color: {c['text']};
}}
#Prompt:focus {{ border-color: {c['accent']}; }}
/* Minimise, maximise and close: three circles in the corner, the way the
   desktop draws them. The name is written under `#HeaderBar` rather than
   alone because `#HeaderBar QPushButton` above is the more specific
   selector of the two, and its eight-pixel radius won every argument --
   which is how three round buttons came out as rounded squares. Half of
   twenty-eight is fourteen, and a radius of half the box is a circle. */
#HeaderBar #WindowButton {{
    /* The window's own ground, which is the colour furthest from the
       header's in both themes -- lighter in one, darker in the other --
       and so the one that makes a circle on the header read as a circle.
       `sunk` is a hair away from the header in the light theme. */
    background: {c['window']};
    border: none;
    border-radius: 14px;
    padding: 5px;
    /* The header's buttons carry a minimum width so that a painted mark
       is not clipped to a sliver. These are square by their own doing,
       and that minimum made them 38 wide: a pill, not a circle. */
    min-width: 0;
}}
/* All three hover the same way, including close. The red it used to turn
   is Windows' habit and Firefox's, not the desktop's: Web's close button
   lights like its neighbours. It also put a dark red under a grey glyph,
   which is the one place on the window where what the button does had
   better stay legible. */
#HeaderBar #WindowButton:hover {{ background: {c['line']}; }}
/* A podcast on the home page: its cover, what it says it is, and where it
   has got to. A card is a button with a layout inside it, so the rule
   carries the ground and the edge and nothing about text -- the lines are
   labels, named below, and the padding is the layout's. */
#HomeCard {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 12px;
    padding: 0;
}}
#HomeCard:hover {{ border-color: {c['accent']}; }}
#HomeCardTitle {{ font-weight: bold; }}
/* The pin and the cross in a card's corner. Quiet: they are what you can
   do to the card, not what the card is. */
#CardTool {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 2px;
}}
#CardTool:hover {{ background: {c['sunk']}; }}
#HomeCardText {{ color: {c['text_dim']}; font-size: {c['pt_small']}pt; }}
/* What the card says under its own breath: how many episodes, which was
   last, what there is to do next. */
#HomeCardQuiet {{ color: {c['text_faint']}; font-size: {c['pt_small']}pt; }}
/* A tip: worth reading on the way past, which the grey line under a grey
   line was not -- the two quietest things on the page were the only two
   with something to say. A soft accent ground, and a bulb beside it that
   says "worth knowing" where a warning mark would say "something is
   wrong". */
#HomeTip {{
    background: {c['accent_soft']};
    border: 1px solid {c['accent_soft']};
    border-radius: 10px;
}}
#HomeTipWord {{ color: {c['text']}; font-size: {c['pt_small']}pt; }}
#HomeTipMark {{ background: transparent; }}
/* What the project has to say about this build. Quiet: a yellow border
   and a warning sign made "come and write a plugin" look like an error
   somebody was supposed to do something about. It is a note at the top of
   a page, so it is drawn as one. */
#HomeNotice {{
    background: {c['sunk']};
    border: 1px solid {c['hairline']};
    border-radius: 10px;
}}
#HomeNoticeWord {{ color: {c['text_dim']}; font-size: {c['pt_small']}pt; }}
/* A step's mark on a card. A button, because pressing one opens that step,
   and nothing about it should say "button": it is a mark in a row of marks
   and a frame round each would be a row of boxes. */
#CardStep {{
    background: transparent;
    border: none;
    padding: 0;
}}
#CardStep:hover {{ background: {c['accent_soft']}; border-radius: 4px; }}
/* The sections of Settings, which are drawn in the sidebar while that
   page is open: the sidebar's own ground and edge, not a card's. Without
   the first two lines it keeps the border and the rounded corners every
   other list has, and a card down the left of the window is not a
   sidebar. */
#SettingsSections {{
    background: {c['sunk']};
    border: none;
    border-right: 1px solid {c['line']};
    border-radius: 0;
    padding: 12px 6px;
}}
#SettingsSections::item {{ padding: 8px 10px; border-radius: 8px; }}
#SettingsSections::item:selected {{
    background: {c['accent_soft']};
    color: {c['accent']};
}}
#BookmarkList {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 10px;
}}
#BookmarkRows {{ background: transparent; }}
/* --- a step, wherever it is drawn ---
   A mark and a name, the way a bookmark bar is a favicon and a title. The
   state is in the mark and nowhere else: a strip of coloured grounds reads
   as a row of warnings, and what varies between steps should be the
   smallest thing on the row rather than the largest. Shape as well as
   colour, because colour alone does not say "done" to every reader -- each
   state has a mark of its own, painted by `icons` in the colour
   `window.PILL` names, which is why no colour for it is written here. */
#Chip {{
    /* Explicitly nothing: a styled widget with no ground named paints its
       palette's own, which on the dark theme drew a lighter box round every
       step. */
    background: transparent;
    border-radius: 10px;
    border: 1px solid transparent;
}}
#Chip:hover {{ background: {c['sunk']}; }}
#ChipMark, #StateMark {{ background: transparent; }}
#ChipWord {{ color: {c['text_dim']}; background: transparent; }}
#StateWord {{ font-size: {c['pt_tiny']}pt; color: {c['text_faint']};
              background: transparent; }}
/* The phase you are in, on the strip. The ring and the darker word say
   "here", while the mark goes on saying how the work is going: two signals
   instead of one fighting the other. The strip said how every phase was
   going and nothing about which one you were in, which is the one question
   the control is there to answer. */
/* A step nothing installed can serve. Drawn, because the workflow is a
   map and a map with its unreachable parts rubbed out is not one -- but
   drawn faded, because it cannot be worked on until something serves it. */
#Chip[state="needs_plugin"] #ChipWord {{ color: {c['text_faint']}; }}
#Chip[current="true"] {{ border-color: {c['accent']}; }}
#Chip[current="true"] #ChipWord {{ color: {c['text']}; font-weight: bold; }}

/* --- the drawer at the foot of the window --- */
#BottomPanel {{
    background: {c['window']};
    border-top: 1px solid {c['line']};
}}
/* A tab reads as a tab when the one you are on is lit; the rest are quiet
   enough not to compete with the work above them. */
#PanelTab {{
    color: {c['text_dim']};
    font-size: {c['pt_small']}pt;
    padding: 2px 10px;
    border-radius: 5px;
}}
#PanelTab:hover {{ color: {c['text']}; }}
#PanelTab:checked {{
    background: {c['sunk']};
    color: {c['accent']};
    font-weight: bold;
}}

/* --- status bar --- */
/* The strip carries the background and the line above it; the labels inside
   it carry the words. One widget cannot do both now that the progress bar
   sits in there: the label's own top border would draw a second line across
   the middle of the strip. */
#StatusStrip {{
    background: {c['header']};
    border-top: 1px solid {c['line']};
}}
/* On top of the drawer when it is open, so the line goes under it instead:
   a tab belongs above what it opens, and the strip is the lid rather than
   the floor. */
#StatusStrip[above="true"] {{
    border-top: none;
    border-bottom: 1px solid {c['line']};
}}
#StatusBar {{
    color: {c['text_dim']};
    font-size: {c['pt_small']}pt;
}}
#TaskPercent {{
    color: {c['text_dim']};
    font-size: {c['pt_small']}pt;
}}

/* --- what a feed is missing, as a list to click through --- */
/* Left, not centred: it is a row in a list, and a row of centred labels of
   different lengths has no edge for the eye to follow. Accent-coloured
   because each one goes somewhere. */
#MissingField {{
    text-align: left;
    color: {c['accent']};
    padding: 4px 6px;
}}

/* --- an image field's own picture --- */
/* A thin frame, because a cover with a pale edge on a pale background has no
   edge at all, and the point of showing it is to see what was chosen. */
#Artwork {{
    border: 1px solid {c['line']};
    border-radius: 4px;
    padding: 2px;
}}

/* --- the command palette --- */
#Palette {{
    background: {c['surface']};
    border: 1px solid {c['line']};
    border-radius: 11px;
}}
#PaletteSection {{
    color: {c['text_faint']};
    font-size: {c['pt_tiny']}pt;
    font-weight: bold;
    padding: 8px 12px 2px 12px;
}}

/* A scroll area and its viewport fall back to Qt's own palette otherwise, which
   is light whatever the theme says. */
QScrollArea, QScrollArea > QWidget > QWidget {{
    background: transparent;
    border: none;
}}

/* Inside the margin, so it never sits on a card's border -- but wide enough
   and dark enough to be seen. It was four pixels of the line colour, which on
   the light theme is near-white on white: a list of eight plugins looked like
   a list of two, because nothing on screen said there was more below. */
QScrollBar:vertical {{ background: transparent; width: 14px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{
    background: {c['text_faint']};
    border-radius: 4px;
    min-height: 32px;
    margin: 0 2px;
}}
QScrollBar::handle:vertical:hover {{ background: {c['text_dim']}; }}
/* The horizontal one was never styled, so what scrolls sideways -- the log,
   which does not wrap its lines -- drew the platform's own white bar across a
   dark theme. The workflow strip has no bar at all; it is moved by the wheel. */
QScrollBar:horizontal {{ background: transparent; height: 14px; margin: 2px 4px; }}
QScrollBar::handle:horizontal {{
    background: {c['text_faint']};
    border-radius: 4px;
    min-width: 32px;
    margin: 2px 0;
}}
QScrollBar::handle:horizontal:hover {{ background: {c['text_dim']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QProgressBar {{
    background: {c['sunk']};
    border: none;
    border-radius: 3px;
    height: 6px;
    text-align: center;
}}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}
QSplitter::handle {{ background: {c['line']}; }}

/* --- the player in the drawer --- */
#PlayerTitle {{ font-weight: bold; }}
#PlayerTime {{ color: {c['text_dim']}; font-size: {c['pt_small']}pt; }}
/* A square for the artwork that is a square before any artwork arrives:
   without a ground the row jumps sideways when a cover is set. */
/* The same corner the cover itself is cut with, so the empty square and
   the artwork that replaces it are the same shape. */
#PlayerCover {{ background: {c['sunk']}; border-radius: 9px; }}
#PlayerMark {{ background: transparent; }}
/* Narrower than an ordinary button: there are seven of them in a row, and
   the ordinary padding pushed the position bar out of the window. */
#PlayerButton {{ padding: 4px 8px; min-width: 0; }}
#PlayerButton:checked {{
    background: {c['accent_soft']};
    border-color: {c['accent']};
    color: {c['accent']};
}}
QSlider::groove:horizontal {{
    background: {c['sunk']};
    border-radius: 3px;
    height: 6px;
}}
QSlider::sub-page:horizontal {{
    background: {c['accent']};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {c['accent']};
    border-radius: 6px;
    width: 12px;
    /* Half the handle's height each side, so it sits on the groove rather
       than inside it and the groove keeps its six pixels. */
    margin: -3px 0;
}}
QSlider::handle:horizontal:disabled {{ background: {c['text_faint']}; }}
QSlider::sub-page:horizontal:disabled {{ background: {c['text_faint']}; }}
"""
