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
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QCompleter,
                               QDateEdit, QFileDialog, QHBoxLayout,
                               QLabel, QLayout, QLineEdit, QPlainTextEdit,
                               QPushButton, QRadioButton, QScrollArea,
                               QSizePolicy, QSpinBox, QToolButton,
                               QVBoxLayout, QWidget)

from .. import fields as F
from .. import workflow as W
from ..i18n import t
from . import icons
from .screens import (CheckBox, _card_frame, _clear, _icon_button,
                      _label, _screen)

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
    """A path, a Browse button, a Remove button, and the picture itself.

    An image field was a line of text, which is the one kind of value you
    cannot check by reading it: a cover that is the wrong file, or the right
    file scaled to 300 pixels, looks exactly like the right one written down.
    So whatever the path points at is drawn under it.
    """

    chosen = Signal(str)

    #: How big the picture is drawn. A cover is square and large -- Apple
    #: asks for at least 1400 pixels -- so it is scaled to something that
    #: shows what was chosen without pushing the rest of the form off screen.
    PREVIEW = 96

    #: As wide as the header's own icon-only buttons.
    BUTTON = 32

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        self._caption = caption
        #: The path the picture on show was loaded from. A path is typed one
        #: letter at a time, and loading a 3000-pixel JPEG per keystroke is
        #: work nobody asked for.
        self._showing = ""

        # A widget holding the row rather than a layout inside a layout: a
        # bare sub-layout belongs to Python and to Qt both once the form that
        # holds it is cleared, which is a crash with nothing in the stack.
        top = QWidget()
        row = QHBoxLayout(top)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.line = QLineEdit()
        browse = QPushButton(t("fields.browse"))
        browse.clicked.connect(self._ask)
        icons.apply(browse, "folder")
        # Browse can only ever put a path in. Taking one out meant selecting
        # the line and deleting it by hand -- which works, and which nothing
        # on screen says, so a cover picked by mistake looked permanent.
        self.forget = QPushButton()
        self.forget.setFixedWidth(self.BUTTON)
        self.forget.setToolTip(t("fields.forget"))
        self.forget.clicked.connect(self.forget_it)
        icons.apply(self.forget, "remove")
        row.addWidget(self.line, 1)
        row.addWidget(browse)
        row.addWidget(self.forget)

        self.artwork = QLabel()
        self.artwork.setObjectName("Artwork")
        self.artwork.hide()

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(top)
        column.addWidget(self.artwork, 0, Qt.AlignmentFlag.AlignLeft)
        # Whatever puts a path in the line -- the form filling itself in, the
        # file chooser, somebody typing -- goes through here.
        self.line.textChanged.connect(self.draw_picture)
        # Off while there is nothing to take away, rather than gone: a button
        # that comes and goes moves everything beside it.
        self.line.textChanged.connect(self._only_when_there_is_one)
        self._only_when_there_is_one("")

    def draw_picture(self, path: str) -> None:
        """Show what *path* points at, or nothing if it is not an image.

        Nothing rather than a broken-image mark: a field that has never been
        filled in is not an error, and the empty space under it is the
        picture's place.
        """
        path = path.strip()
        if path == self._showing:
            return
        self._showing = path
        picture = QPixmap(path) if path and os.path.isfile(path) else QPixmap()
        if picture.isNull():
            self.artwork.clear()
            self.artwork.hide()
            return
        self.artwork.setPixmap(picture.scaled(
            self.PREVIEW, self.PREVIEW, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        # The size it really is, which is what a directory refusing it will
        # have looked at. Not translated: two numbers and a sign.
        self.artwork.setToolTip(f"{picture.width()} × {picture.height()}")
        self.artwork.show()

    def _only_when_there_is_one(self, path: str) -> None:
        self.forget.setEnabled(bool(path.strip()))

    def forget_it(self) -> None:
        """Take the file out of the field.

        The file itself is left where it is: this field is a path, and a form
        that deleted somebody's artwork because they picked the wrong one
        would be a form nobody dared use.
        """
        if not self.line.text().strip():
            return
        self.line.clear()
        # The same signal the chooser sends, so the empty value is saved the
        # same way a chosen one is.
        self.chosen.emit("")

    def _ask(self) -> None:
        picked, _filter = QFileDialog.getOpenFileName(
            self, self._caption, os.path.expanduser("~"),
            "Images (*.png *.jpg *.jpeg *.webp)")
        if picked:
            self.line.setText(picked)
            self.chosen.emit(picked)


class Choices(QWidget):
    """A few fixed values, as a row of radio buttons.

    A drop-down hides every option but the chosen one and takes two clicks
    to change it. With three of them there is nothing worth hiding, and the
    whole point of these fields -- that the values are fixed and few -- is
    said by the control itself.

    Beyond a handful the row is wider than the form, and the editor keeps
    the drop-down for those.
    """

    changed = Signal(str)

    def __init__(self, choices, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(14)
        self._buttons: dict = {}
        # One group, so choosing one lets the last one go. Qt groups radio
        # buttons by their parent otherwise, and a form has several rows of
        # them under one parent.
        self._group = QButtonGroup(self)
        # "Not set" first: every one of these fields is optional, and a form
        # that cannot be put back to empty decides for you.
        for value, said in [("", t("fields.unset"))] + [(c, c) for c in choices]:
            button = QRadioButton(said)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(button)
            self._buttons[value] = button
            button.toggled.connect(
                lambda on, which=value: on and self.changed.emit(which))
            row.addWidget(button)
        row.addStretch(1)
        self._buttons[""].setChecked(True)

    def value(self) -> str:
        """What is chosen, or the empty string."""
        for value, button in self._buttons.items():
            if button.isChecked():
                return value
        return ""

    def set_value(self, value) -> None:
        """Fill it in from the show file, without reporting it back as an
        edit: being told what a field holds is not somebody changing it."""
        wanted = "" if value is None else str(value)
        button = self._buttons.get(wanted, self._buttons[""])
        was = button.blockSignals(True)
        button.setChecked(True)
        button.blockSignals(was)


class _TagLine(QLineEdit):
    """The line you type a tag into. Backspace in an empty one takes the
    last tag back, which is what every field of this shape does."""

    backed_out = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Backspace and not self.text():
            self.backed_out.emit()
            return
        super().keyPressEvent(event)


class TagField(QWidget):
    """A few of a fixed vocabulary, as tags on one line.

    What a category is: Apple publishes the list, reads the first few, and
    matches nothing spelled any other way -- so a line to type into was a
    line to get wrong, and three drop-downs side by side said that badly:
    an empty slot looks like a thing that has to be filled in.

    So: one field, with the list behind it. The names complete as they are
    typed, Return makes a tag, and the tags sit in the line like the
    addresses in a mail client's To field. A value already in the show that
    is not on the list is kept as a tag of its own -- a show imported from
    somebody else's feed is not a show to quietly edit.
    """

    changed = Signal()

    def __init__(self, choices, limit: int = 3, parent=None):
        super().__init__(parent)
        self._choices = tuple(choices)
        self._limit = limit
        self._tags: list = []

        self._line = _TagLine()
        self._line.setObjectName("TagLine")
        self._line.setPlaceholderText(t("fields.tag_hint"))
        self._line.returnPressed.connect(self._accept)
        self._line.backed_out.connect(self._take_the_last_one_back)
        completer = QCompleter(sorted(self._choices), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(
            QCompleter.CompletionMode.PopupCompletion)
        completer.activated.connect(self._add)
        completer.popup().setObjectName("Suggestions")
        self._line.setCompleter(completer)

        # The tags in a row of their own, so emptying them is `_clear` --
        # which is where the "unparent before deleting or the old widgets
        # go on painting" rule is written down once.
        self._tagged = QHBoxLayout()
        self._tagged.setContentsMargins(0, 0, 0, 0)
        self._tagged.setSpacing(6)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(6)
        self._row.addLayout(self._tagged)
        self._row.addWidget(self._line, 1)
        self._draw()

    # -- what is in it -----------------------------------------------------
    def values(self) -> list:
        """The tags, in the order they were made."""
        return list(self._tags)

    def set_values(self, values) -> None:
        """Fill it from the show file."""
        self._tags = [str(one) for one in values if str(one).strip()]
        del self._tags[self._limit:]
        self._draw()

    def _add(self, said: str) -> None:
        """One more tag, if there is room and it is not there already."""
        said = said.strip()
        if not said or said in self._tags or len(self._tags) >= self._limit:
            return
        self._tags.append(said)
        self._line.clear()
        self._draw()
        self.changed.emit()

    def _accept(self) -> None:
        """Return: the name itself if it is one, the one completion if the
        text names only one, and otherwise nothing -- the list is on screen
        under the field, which says more than an error would."""
        said = self._line.text().strip()
        if not said:
            return
        lowered = said.lower()
        exact = [one for one in self._choices if one.lower() == lowered]
        near = [one for one in self._choices if lowered in one.lower()]
        if exact:
            self._add(exact[0])
        elif len(near) == 1:
            self._add(near[0])

    def _take_the_last_one_back(self) -> None:
        if not self._tags:
            return
        self._line.setText(self._tags.pop())
        self._draw()
        self.changed.emit()

    def _remove(self, said: str) -> None:
        self._tags = [one for one in self._tags if one != said]
        self._draw()
        self.changed.emit()

    # -- how it looks ------------------------------------------------------
    def _draw(self) -> None:
        """The tags, then the line, then whatever room is left."""
        _clear(self._tagged)
        for said in self._tags:
            self._tagged.addWidget(self._tag(said))
        full = len(self._tags) >= self._limit
        self._line.setEnabled(not full)
        self._line.setToolTip(t("fields.tag_full", count=self._limit)
                              if full else "")

    def _tag(self, said: str) -> QWidget:
        tag = QWidget()
        tag.setObjectName("Tag")
        tag.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(tag)
        row.setContentsMargins(9, 2, 4, 2)
        row.setSpacing(4)
        row.addWidget(_label(said, "TagWord"))
        drop = _icon_button("TagRemove", "remove", t("fields.tag_remove"),
                            "accent")
        drop.clicked.connect(lambda _checked=False, which=said:
                             self._remove(which))
        row.addWidget(drop)
        return tag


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


def marked(widget: QWidget, required: bool) -> QWidget:
    """*widget*, with a red asterisk beside it when the field is required.

    Beside the label for most fields and beside the control for a checkbox,
    which carries its own label -- so the mark is always next to the words
    naming the field rather than floating over an empty row.
    """
    if not required:
        return widget
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    mark = _label("*", "RequiredMark")
    mark.setToolTip(t("fields.required"))
    row.addWidget(widget)
    row.addWidget(mark)
    row.addStretch(1)
    return holder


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

    #: Up to this many fixed values are offered as radio buttons, and more
    #: than this as a drop-down. Four fits the width of a form; the only
    #: field with more is `medium`, whose seven would be a row wider than
    #: the page.
    RADIOS = 4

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
        # Kept, so one row can be scrolled into view: a list of what is
        # missing points at a field, and a field below the fold is one the
        # user has to go and find.
        self._area = QScrollArea()
        self._area.setWidgetResizable(True)
        self._area.setFrameShape(QScrollArea.Shape.NoFrame)
        self._area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._area.setWidget(page)

        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(self._area)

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
                column.addWidget(
                    self._row(definition, values.get(definition.key)))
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

    def _row(self, definition: F.FieldDef, value) -> QWidget:
        """One field: its label above its control.

        A widget rather than a bare layout, because the form is cleared and
        built again whenever it is opened: a sub-layout added to another
        layout still belongs to Python, and one the form takes back out and
        Qt also destroys is freed twice -- a crash in the event loop with
        nothing in it to say which redraw was to blame.
        """
        holder = QWidget()
        row = QVBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        # A checkbox carries its own label; a separate one above an empty box
        # reads as a label that lost its field.
        if definition.type != "bool":
            row.addWidget(marked(_label(label_for(definition), "FieldLabel"),
                                 definition.required))
        control = self._control(definition)
        self._controls[definition.key] = control
        control.blockSignals(True)
        try:
            self._fill(control, definition, value)
        finally:
            control.blockSignals(False)
        row.addWidget(marked(control, definition.required
                             and definition.type == "bool"))
        return holder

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
        if kind == "choice" and len(definition.choices) <= self.RADIOS:
            box = Choices(definition.choices)
            box.changed.connect(
                lambda which, d=definition: self._report(d, which))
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
        if kind == "duration":
            # Read, never typed: the length of an episode is a fact about
            # its audio, written by whatever imported or mixed it. A box
            # to type it into invites a number that contradicts the file,
            # and the feed would then carry the typing rather than the
            # audio.
            box = _label("", "FieldFixed")
            box.setToolTip(t("fields.from_audio"))
            box.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse)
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
        if kind == "list" and definition.choices:
            # A list out of a fixed vocabulary is completed, not typed from
            # memory: the names are exact and a near miss matches nothing.
            box = TagField(definition.choices, F.CATEGORY_LIMIT)
            box.changed.connect(
                lambda d=definition, b=box: self._report(d, b.values()))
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
            if isinstance(control, Choices):
                control.set_value(value)
            else:
                at = control.findData("" if value is None else str(value))
                control.setCurrentIndex(max(0, at))
        elif kind == "duration":
            # Seconds in the file, hours and minutes on the screen.
            control.setText(F.spoken(value) or t("fields.from_audio"))
        elif kind == "number":
            control.setValue(int(value) if value not in (None, "") else 0)
        elif kind == "date":
            said = QDate.fromString(str(value or ""), "yyyy-MM-dd")
            control.setDate(said if said.isValid() else QDate.currentDate())
        elif kind == "image":
            control.line.setText("" if value is None else str(value))
        elif kind == "list":
            values = (value if isinstance(value, (list, tuple))
                      else ([] if value in (None, "") else [value]))
            if isinstance(control, TagField):
                control.set_values(values)
            else:
                control.setText(", ".join(str(one) for one in values))
        else:
            control.setText("" if value is None else str(value))

    def focus_field(self, key: str) -> bool:
        """Put the cursor in one field, scrolling it into view.

        Says whether it found one. A form is as long as the vocabulary is, so
        a list of what is missing has to be able to point at a row rather
        than naming it and leaving the user to scroll.
        """
        control = self._controls.get(key)
        if control is None:
            return False
        self._area.ensureWidgetVisible(control)
        control.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def _report(self, definition: F.FieldDef, value) -> None:
        self.edited.emit(definition.key, value)
