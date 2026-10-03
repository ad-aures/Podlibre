"""
Building a plugin's screen from its description.

A plugin cannot draw. It declares a surface and hands over a list of widgets it
would like, in TOML; this module turns that into real widgets, collects what the
user types, and reports which command they pressed. The plugin never holds a
widget, never runs in this process, and cannot invent a control Podlibre has not
heard of.

That is a real constraint and it is the point. A plugin that could build widgets
would run inside the window, and one slow line in one plugin would freeze
Podlibre. It also means a plugin author never learns a toolkit, which is most of
what "creating a plugin must be easy" amounts to.

The vocabulary below covers forms, lists, progress and prose. When it cannot
express something a plugin genuinely needs, the answer is a new widget kind that
every plugin gets — not an exception for one.
"""
from __future__ import annotations

import tomllib

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

#: Every widget a plugin may ask for. See ``docs/plugins/surfaces.md``.
KINDS = ("heading", "text", "input", "url", "number", "choice", "switch",
         "list", "button", "progress", "separator")


class ViewError(Exception):
    """A view description that cannot be built. Names the widget and the key."""


def parse(text: str, where: str = "view") -> list[dict]:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ViewError(f"{where}: not valid TOML: {exc}") from exc
    widgets = raw.get("widgets")
    if not isinstance(widgets, list):
        raise ViewError(f"{where}: expected [[widgets]] entries")
    for n, widget in enumerate(widgets, start=1):
        if not isinstance(widget, dict) or "kind" not in widget:
            raise ViewError(f"{where}: widget #{n} has no kind")
        if widget["kind"] not in KINDS:
            raise ViewError(
                f"{where}: widget #{n} asks for {widget['kind']!r}, which is not "
                f"one of {', '.join(KINDS)}")
    return widgets


def load(path: str) -> list[dict]:
    with open(path, "rb") as handle:
        return parse(handle.read().decode("utf-8"), path)


class PluginScreen(QWidget):
    """One plugin's screen, built from its description.

    ``command_requested`` carries the command id and everything the user has
    typed, which the window hands to the supervisor. Nothing here waits for the
    answer: it arrives later, through :meth:`apply`.
    """

    command_requested = Signal(str, dict)

    def __init__(self, title: str, widgets: list[dict], translate=None,
                 parent=None):
        super().__init__(parent)
        self._translate = translate or (lambda key: key)
        self._fields: dict[str, QWidget] = {}
        self._lists: dict[str, QListWidget] = {}
        self._selection_names: dict[str, str] = {}
        self._row_shapes: dict[str, dict] = {}
        self._bars: dict[str, QProgressBar] = {}
        # Where each string from the view was put, so it can be put back when
        # the language changes: (widget, setter name, the view's own value).
        self._translatable: list[tuple] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 22, 26, 20)
        outer.setSpacing(10)
        # A view that opens with its own heading says the name itself; adding
        # the plugin's on top of it prints the same thing twice.
        self.title = None
        if not (widgets and widgets[0].get("kind") == "heading"):
            self.title = self._titled(title)
            outer.addWidget(self.title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self._body = QVBoxLayout(body)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        row: list[QPushButton] = []
        for widget in widgets:
            built = self._build(widget)
            if isinstance(built, QPushButton):
                row.append(built)
                continue
            self._flush(row)
            if built is not None:
                self._body.addWidget(built)
        self._flush(row)
        self._body.addStretch(1)

        self.status = QLabel("")
        self.status.setObjectName("ScreenSubtitle")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)

    # -- building ----------------------------------------------------------
    def _titled(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("ScreenTitle")
        return label

    def _text(self, value) -> str:
        """``@some.key`` means look it up in the plugin's own catalogue."""
        if isinstance(value, str) and value.startswith("@"):
            return self._translate(value[1:])
        return "" if value is None else str(value)

    def _says(self, widget, setter: str, value):
        """Set a string from the view, and remember how, for retranslation.

        Each kind of widget carries its label somewhere different, so the only
        way to put the strings back later is to note where each one went as it
        is set. Returns the widget, so it reads as part of building it.
        """
        getattr(widget, setter)(self._text(value))
        self._translatable.append((widget, setter, value))
        return widget

    def _flush(self, row: list[QPushButton]) -> None:
        if not row:
            return
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for button in row:
            layout.addWidget(button)
        layout.addStretch(1)
        self._body.addWidget(holder)
        row.clear()

    def _labelled(self, widget: QWidget, text: str, value=None) -> QWidget:
        if not text:
            return widget
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        label = QLabel()
        label.setObjectName("PhaseHeading")
        self._says(label, "setText", value)
        layout.addWidget(label)
        layout.addWidget(widget)
        return holder

    def _build(self, spec: dict) -> QWidget | None:
        kind = spec["kind"]
        widget_id = spec.get("id")
        label = self._text(spec.get("label"))

        if kind == "heading":
            built = QLabel()
            built.setObjectName("ScreenTitle")
            return self._says(built, "setText", spec.get("text"))

        if kind == "text":
            built = QLabel()
            built.setObjectName("ScreenSubtitle")
            built.setWordWrap(True)
            return self._says(built, "setText", spec.get("text"))

        if kind == "separator":
            line = QFrame()
            line.setFrameShape(QFrame.Shape.HLine)
            return line

        if kind in ("input", "url"):
            field = QLineEdit()
            self._says(field, "setPlaceholderText", spec.get("placeholder"))
            field.setText(self._text(spec.get("value")))
            self._remember(widget_id, field)
            return self._labelled(field, label, spec.get("label"))

        if kind == "number":
            field = QSpinBox()
            field.setRange(int(spec.get("min", 0)), int(spec.get("max", 10 ** 6)))
            field.setValue(int(spec.get("value", 0)))
            self._remember(widget_id, field)
            return self._labelled(field, label, spec.get("label"))

        if kind == "choice":
            field = QComboBox()
            for option in spec.get("options", []):
                field.addItem(self._text(option), option)
            self._remember(widget_id, field)
            return self._labelled(field, label, spec.get("label"))

        if kind == "switch":
            field = QCheckBox()
            self._says(field, "setText", spec.get("label"))
            field.setChecked(bool(spec.get("value", False)))
            self._remember(widget_id, field)
            return field

        if kind == "list":
            listing = QListWidget()
            listing.setObjectName("Card")
            listing.setMinimumHeight(140)
            if spec.get("selectable"):
                listing.setSelectionMode(
                    QListWidget.SelectionMode.ExtendedSelection)
            if widget_id:
                self._lists[widget_id] = listing
                # What the selection is called when it reaches the command. A
                # list is usually named for what it shows -- `episodes` -- and
                # the command usually wants something else -- `guids`.
                self._selection_names[widget_id] = spec.get(
                    "selection_as", f"{widget_id}_selected")
                # How to read a row. Without this the builder would have to
                # know what the plugin's dictionaries look like, which is the
                # plugin's business and nobody else's.
                self._row_shapes[widget_id] = {
                    "text": spec.get("text_key", "title"),
                    "detail": tuple(spec.get("detail_keys", ())),
                    "value": spec.get("value_key", "id"),
                }
            return self._labelled(listing, label, spec.get("label"))

        if kind == "progress":
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.hide()
            if widget_id:
                self._bars[widget_id] = bar
            return bar

        if kind == "button":
            button = QPushButton()
            self._says(button, "setText",
                       spec.get("label") if spec.get("label") else spec.get("text"))
            if spec.get("variant"):
                button.setProperty("variant", spec["variant"])
            command = spec.get("command", "")
            button.clicked.connect(
                lambda _=False, c=command: self.command_requested.emit(c, self.values()))
            button.setEnabled(bool(command))
            return button

        raise ViewError(f"{kind!r} is not a widget Podlibre builds")

    def _remember(self, widget_id: str | None, widget: QWidget) -> None:
        if widget_id:
            self._fields[widget_id] = widget

    # -- what the user typed ----------------------------------------------
    def retranslate(self) -> None:
        """Put every string from the view back, in the new language.

        The plugin is not asked and nothing the user typed is lost: a view is
        data, and each string's destination was noted as it was first set.
        """
        for widget, setter, value in self._translatable:
            getattr(widget, setter)(self._text(value))

    def values(self) -> dict:
        out = {}
        for key, widget in self._fields.items():
            if isinstance(widget, QLineEdit):
                out[key] = widget.text().strip()
            elif isinstance(widget, QSpinBox):
                out[key] = widget.value()
            elif isinstance(widget, QComboBox):
                out[key] = widget.currentData()
            elif isinstance(widget, QCheckBox):
                out[key] = widget.isChecked()
        for key, listing in self._lists.items():
            chosen = [i.data(Qt.ItemDataRole.UserRole) for i in listing.selectedItems()]
            if chosen:
                out[self._selection_names[key]] = chosen
        return out

    # -- what came back ----------------------------------------------------
    def apply(self, result) -> None:
        """Fill the screen from a command's answer.

        A key matching a widget's id updates that widget. So a command returning
        ``{"episodes": [...]}`` fills the list called ``episodes``, and the
        plugin never has to say how.
        """
        if not isinstance(result, dict):
            return
        for key, value in result.items():
            if key in self._lists and isinstance(value, list):
                self._fill(self._lists[key], value, self._row_shapes.get(key, {}))
            elif key in self._fields and isinstance(self._fields[key], QLineEdit):
                self._fields[key].setText(str(value))

    #: A row's height. Rows at the font's own height read as a wall of text;
    #: this is what the command palette uses, so a plugin's list looks like
    #: the rest of the application rather than like a spreadsheet.
    ROW_HEIGHT = 28

    @staticmethod
    def _fill(listing: QListWidget, rows: list, shape: dict) -> None:
        """Draw a plugin's rows, reading them the way its view said to."""
        text_key = shape.get("text", "title")
        detail_keys = shape.get("detail", ())
        value_key = shape.get("value", "id")

        listing.clear()
        for row in rows:
            if isinstance(row, dict):
                text = str(row.get(text_key, row))
                extra = [str(row[k]) for k in detail_keys if row.get(k)]
                if extra:
                    text = f"{text}      ·  {'  ·  '.join(extra)}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole,
                             row.get(value_key, text))
            else:
                item = QListWidgetItem(str(row))
                item.setData(Qt.ItemDataRole.UserRole, row)
            item.setSizeHint(QSize(0, PluginScreen.ROW_HEIGHT))
            listing.addItem(item)

    def set_progress(self, widget_id: str, done: int, total: int | None,
                     note: str = "") -> None:
        bar = self._bars.get(widget_id)
        if bar is None:
            return
        bar.show()
        if total:
            bar.setRange(0, total)
            bar.setValue(done)
        else:
            bar.setRange(0, 0)          # indeterminate
        if note:
            self.status.setText(note)

    def say(self, text: str) -> None:
        self.status.setText(text)
