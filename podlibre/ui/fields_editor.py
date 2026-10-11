"""
The metadata editor: every field a show or an episode has, as a form.

Generated from the catalogue rather than written out by hand. The catalogue
already knows each field's target, type, permitted values and owner, so a hand-
built form would be a second list of the same thing -- and the one that goes
stale, because a plugin can add a field at runtime and no hand-built form would
ever show it.

What this means in practice: a plugin that declares a field gets an editor for
it, in a group under its own name, without writing any UI at all.

Values are saved as you leave a field rather than behind a Save button. The
workflow's completion is derived from the values, so a step ticks itself the
moment its field has something in it, and a Save button would put a second,
losable step between typing and that happening.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDateEdit, QFileDialog, QHBoxLayout,
                               QLayout, QLineEdit, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout,
                               QWidget)

from .. import fields as F
from .. import workflow as W
from ..i18n import t
from .screens import CheckBox, _card_frame, _clear, _label, _screen

#: Which group a field belongs to, in the order the groups are shown. The
#: iTunes layer first because it is what every directory reads.
LAYERS = ((F.OWNER_ITUNES, "fields.group.itunes"),
          (F.OWNER_PODCAST2, "fields.group.podcast2"))


class TextBox(QPlainTextEdit):
    """A multi-line box that says when you have finished with it.

    QPlainTextEdit has no `editingFinished`, and saving on every keystroke
    would write to the show on each letter typed.
    """

    done = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.done.emit()


class FileRow(QWidget):
    """A path and a Browse button, for a field holding an image."""

    chosen = Signal(str)

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        self._caption = caption
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.line = QLineEdit()
        browse = QPushButton(t("fields.browse"))
        browse.clicked.connect(self._ask)
        row.addWidget(self.line, 1)
        row.addWidget(browse)

    def _ask(self) -> None:
        picked, _filter = QFileDialog.getOpenFileName(
            self, self._caption, os.path.expanduser("~"),
            "Images (*.png *.jpg *.jpeg *.webp)")
        if picked:
            self.line.setText(picked)
            self.chosen.emit(picked)


def in_declared_order(definitions):
    """The shipped fields in the order they were written, plugins after.

    The catalogue sorts by key, which is right for a lookup and wrong for a
    form: it opens on `author` and buries `title` two thirds of the way down.
    The order in `fields.py` is deliberate -- title, description, link,
    language -- and that is the order somebody fills a form in.
    """
    shipped = {(d.target, d.key): n
               for n, d in enumerate(F.shipped_fields())}
    return sorted(definitions,
                  key=lambda d: (shipped.get((d.target, d.key), len(shipped)),
                                 d.key))


def label_for(definition: F.FieldDef) -> str:
    """A field's label, falling back to its key made readable.

    A plugin that ships no catalogue still gets a legible form rather than
    `field.mood` down the side of the screen.
    """
    said = t(definition.label_key) if definition.label_key else definition.key
    if said == definition.label_key:
        # The same id-to-words fallback the workflow uses for an untranslated
        # step, rather than a second spelling of it that forgets hyphens.
        return W.readable(definition.key)
    return said


class FieldsEditor(QWidget):
    """Every field for one target, grouped by who defined it."""

    #: ``(key, value)`` — one field was edited and should be saved.
    edited = Signal(str, object)

    def __init__(self, title_key: str, subtitle_key: str, parent=None):
        super().__init__(parent)
        self._title_key, self._subtitle_key = title_key, subtitle_key
        self._controls: dict[str, QWidget] = {}
        self._definitions: dict[str, F.FieldDef] = {}
        #: Set by the launcher: how to ask for the fields and their values.
        self.fields_from = None

        page, outer, self._headings = _screen(t(title_key), t(subtitle_key))
        self._groups = QVBoxLayout()
        self._groups.setSpacing(10)
        outer.addLayout(self._groups)
        outer.addStretch(1)
        # Without this the scroll area sizes the page to its viewport and the
        # layout compresses every row to fit -- forty fields drawn on top of
        # one another. The constraint makes the page as tall as its contents
        # need, which is what gives the scroll area something to scroll.
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        # The form is taller than any window: 20 fields for a show, 21 for an
        # episode, before a plugin adds its own.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(scroll)

    def show_fields(self, definitions, values: dict) -> None:
        """Draw the form for *definitions*, filled in from *values*."""
        _clear(self._groups)
        self._controls.clear()
        definitions = in_declared_order(definitions)
        self._definitions = {d.key: d for d in definitions}

        for owner, heading_key in self._grouped(definitions):
            self._groups.addWidget(_label(t(heading_key), "SectionHeading"))
            card = _card_frame(margins=(16, 14, 16, 16), spacing=10)
            column = card.layout()
            for definition in owner:
                column.addLayout(self._row(definition, values.get(definition.key)))
            self._groups.addWidget(card)

        if not self._definitions:
            self._groups.addWidget(_label(t("fields.none"), "ScreenSubtitle"))

    def refresh(self) -> None:
        """Ask again for the fields and their values, and draw them.

        The only way the form is filled. It was filled by this *and* pushed
        into from the launcher, which meant the "which definitions, which
        values" rule was written twice per target and the two could disagree --
        and the push ran while the page was hidden, so its work was thrown
        away by the next `showEvent`.
        """
        if self.fields_from is not None:
            self.show_fields(*self.fields_from())

    def showEvent(self, event):
        """Catch up on anything that wrote to the show while this was away.

        The RSS importer fills most of these in, and a plugin may write one at
        any time; a form drawn once at startup would quietly show the values
        from before.
        """
        super().showEvent(event)
        self.refresh()

    def retranslate(self) -> None:
        self._headings[0].setText(t(self._title_key))
        self._headings[1].setText(t(self._subtitle_key))

    # ---- building --------------------------------------------------------
    def _grouped(self, definitions):
        """The fields in groups, shipped layers first and plugins after.

        A plugin's fields go under its own name, so it is clear who asked for
        a field that Podlibre itself knows nothing about.
        """
        groups = []
        for owner, heading_key in LAYERS:
            mine = [d for d in definitions if d.owner == owner]
            if mine:
                groups.append((mine, heading_key))
        others = sorted({d.owner for d in definitions
                         if d.owner not in dict(LAYERS)})
        for owner in others:
            mine = [d for d in definitions if d.owner == owner]
            groups.append((mine, owner))
        return groups

    def _row(self, definition: F.FieldDef, value):
        row = QVBoxLayout()
        row.setSpacing(3)
        # A checkbox carries its own label; a separate one above an empty box
        # reads as a label that lost its field.
        if definition.type != "bool":
            row.addWidget(_label(label_for(definition), "FieldLabel"))
        control = self._control(definition)
        self._controls[definition.key] = control
        control.blockSignals(True)
        try:
            self._fill(control, definition, value)
        finally:
            control.blockSignals(False)
        row.addWidget(control)
        return row

    def _control(self, definition: F.FieldDef) -> QWidget:
        kind = definition.type
        if kind in ("longtext", "html"):
            box = TextBox()
            box.setFixedHeight(96)
            box.done.connect(
                lambda d=definition, b=box: self._report(
                    d, b.toPlainText().strip()))
            return box
        if kind == "bool":
            box = CheckBox(label_for(definition))
            # As wide as it is drawn, so the row holds no blank space that
            # looks like part of the control.
            box.setSizePolicy(QSizePolicy.Policy.Fixed,
                              QSizePolicy.Policy.Fixed)
            box.toggled.connect(lambda on, d=definition: self._report(d, on))
            return box
        if kind == "choice":
            box = QComboBox()
            box.addItem(t("fields.unset"), "")
            for choice in definition.choices:
                box.addItem(choice, choice)
            box.currentIndexChanged.connect(
                lambda _index, d=definition, b=box: self._report(
                    d, b.currentData()))
            return box
        if kind == "number":
            box = QSpinBox()
            box.setRange(0, 100000)
            box.setSpecialValueText(t("fields.unset"))
            box.editingFinished.connect(
                lambda d=definition, b=box: self._report(
                    d, None if b.value() == 0 else b.value()))
            return box
        if kind == "date":
            box = QDateEdit()
            box.setCalendarPopup(True)
            box.setDisplayFormat("yyyy-MM-dd")
            box.editingFinished.connect(
                lambda d=definition, b=box: self._report(
                    d, b.date().toString("yyyy-MM-dd")))
            return box
        if kind == "image":
            box = FileRow(t("fields.choose_image"))
            box.chosen.connect(lambda path, d=definition: self._report(d, path))
            box.line.editingFinished.connect(
                lambda d=definition, b=box: self._report(d, b.line.text().strip()))
            return box
        if kind == "list":
            box = QLineEdit()
            box.setPlaceholderText(t("fields.list_hint"))
            box.editingFinished.connect(
                lambda d=definition, b=box: self._report(
                    d, [part.strip() for part in b.text().split(",")
                        if part.strip()]))
            return box

        box = QLineEdit()
        if kind == "url":
            box.setPlaceholderText("https://")
        elif kind == "duration":
            box.setPlaceholderText("hh:mm:ss")
        box.editingFinished.connect(
            lambda d=definition, b=box: self._report(d, b.text().strip()))
        return box

    # ---- values ----------------------------------------------------------
    def _fill(self, control, definition: F.FieldDef, value) -> None:
        kind = definition.type
        if kind in ("longtext", "html"):
            control.setPlainText("" if value is None else str(value))
        elif kind == "bool":
            control.setChecked(bool(value))
        elif kind == "choice":
            at = control.findData("" if value is None else str(value))
            control.setCurrentIndex(max(0, at))
        elif kind == "number":
            control.setValue(int(value) if value not in (None, "") else 0)
        elif kind == "date":
            said = QDate.fromString(str(value or ""), "yyyy-MM-dd")
            control.setDate(said if said.isValid() else QDate.currentDate())
        elif kind == "image":
            control.line.setText("" if value is None else str(value))
        elif kind == "list":
            control.setText(", ".join(value) if isinstance(value, (list, tuple))
                            else ("" if value is None else str(value)))
        else:
            control.setText("" if value is None else str(value))

    def _report(self, definition: F.FieldDef, value) -> None:
        self.edited.emit(definition.key, value)
