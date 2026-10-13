"""The metadata editor: every field a show or an episode has, as a form.

The point of generating it from the catalogue is that it cannot fall behind
what a show actually holds -- including a field a plugin added at runtime, for
which nobody has written any UI at all. Most of these say that in one way or
another.
"""
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (QApplication, QCheckBox,      # noqa: E402
                               QComboBox, QLabel, QLineEdit,
                               QPlainTextEdit, QSpinBox, QDateEdit)

from PySide6.QtWidgets import QApplication                    # noqa: E402

from podlibre import fields as F, i18n                        # noqa: E402
from podlibre.show import Show                                # noqa: E402
from podlibre.ui.fields_editor import (ChoicePicker,          # noqa: E402
                                       FieldsEditor,
                                       in_declared_order, label_for)


class EditorTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language(os.path.join(ROOT, "locales"), "en")
        self.tmp = tempfile.mkdtemp(prefix="podlibre-editor-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.show = Show.create(os.path.join(self.tmp, "Show"), "Show")
        self.addCleanup(self.show.close)
        self.episode = self.show.add_episode("One")

    def editor(self):
        page = FieldsEditor("show_details.title", "show_details.subtitle")
        self.addCleanup(page.deleteLater)
        return page


class TestWhatItDraws(EditorTestCase):
    def test_every_field_the_show_has_gets_a_control(self):
        page = self.editor()
        definitions = self.show.catalogue.for_target(F.SHOW)
        page.show_fields(definitions, {})
        self.assertEqual(set(page._controls), {d.key for d in definitions})

    def test_a_field_a_plugin_added_is_editable_with_no_ui_written_for_it(self):
        """The reason this is generated rather than written out by hand."""
        self.show.register_fields([F.FieldDef(key="mood", target=F.SHOW,
                                              type="choice",
                                              choices=("calm", "tense"),
                                              owner="mood_plugin")])
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        self.assertIn("mood", page._controls)
        self.assertIsInstance(page._controls["mood"], QComboBox)

    def test_a_plugins_fields_are_grouped_under_its_own_name(self):
        self.show.register_fields([F.FieldDef(key="mood", target=F.SHOW,
                                              owner="mood_plugin")])
        page = self.editor()
        groups = page._grouped(self.show.catalogue.for_target(F.SHOW))
        self.assertIn("mood_plugin", [heading for _fields, heading in groups])

    def test_the_shipped_layers_come_before_a_plugin(self):
        self.show.register_fields([F.FieldDef(key="mood", target=F.SHOW,
                                              owner="mood_plugin")])
        page = self.editor()
        headings = [h for _f, h in
                    page._grouped(self.show.catalogue.for_target(F.SHOW))]
        self.assertLess(headings.index("fields.group.itunes"),
                        headings.index("mood_plugin"))

    def test_title_comes_first_rather_than_alphabetically(self):
        """The catalogue sorts by key, which opens the form on `author`."""
        order = [d.key for d in
                 in_declared_order(self.show.catalogue.for_target(F.SHOW))]
        self.assertEqual(order[0], "title")
        self.assertLess(order.index("description"), order.index("author"))


class TestAControlPerType(EditorTestCase):
    WANTED = {"text": QLineEdit, "url": QLineEdit, "email": QLineEdit,
              "duration": QLineEdit, "longtext": QPlainTextEdit,
              "html": QPlainTextEdit, "bool": QCheckBox, "choice": QComboBox,
              "number": QSpinBox, "date": QDateEdit, "list": QLineEdit}

    def test_each_type_gets_a_control_that_suits_it(self):
        page = self.editor()
        for kind, widget in self.WANTED.items():
            definition = F.FieldDef(
                key=f"a_{kind}", target=F.SHOW, type=kind,
                choices=("one", "two") if kind == "choice" else ())
            self.assertIsInstance(page._control(definition), widget, kind)

    def test_a_list_out_of_a_vocabulary_is_picked_rather_than_typed(self):
        """A category spelled anything but Apple's way matches nothing, so
        the form offers Apple's list instead of a line to type into."""
        page = self.editor()
        definition = F.FieldDef(key="picked", target=F.SHOW, type="list",
                                choices=("one", "two"))
        self.assertIsInstance(page._control(definition), ChoicePicker)

    def test_every_type_in_the_vocabulary_is_handled(self):
        """A new type with no control would silently become a text box."""
        page = self.editor()
        for kind in F.TYPES:
            definition = F.FieldDef(key=f"a_{kind}", target=F.SHOW, type=kind,
                                    choices=("one", "two"))
            self.assertIsNotNone(page._control(definition), kind)
        self.assertEqual(set(F.TYPES) - set(self.WANTED) - {"image"}, set(),
                         "a type exists that this test does not cover")


class TestAnImageFieldShowsThePicture(EditorTestCase):
    """A path is the one kind of value you cannot check by reading it: the
    wrong file and the right one look alike written down.
    """

    def a_picture(self, name: str = "cover.png", size: int = 40) -> str:
        from PySide6.QtGui import QImage, QColor

        picture = QImage(size, size, QImage.Format.Format_RGB32)
        picture.fill(QColor("tomato"))
        where = os.path.join(self.tmp, name)
        self.assertTrue(picture.save(where))
        return where

    def row(self):
        page = self.editor()
        page.show_fields([F.FieldDef(key="image", target=F.SHOW,
                                     type="image")], {})
        return page._controls["image"]

    def test_the_artwork_is_drawn_once_there_is_some(self):
        row = self.row()
        self.assertTrue(row.artwork.isHidden())
        row.line.setText(self.a_picture())
        self.assertFalse(row.artwork.isHidden())
        self.assertFalse(row.artwork.pixmap().isNull())

    def test_it_is_scaled_to_fit_the_form(self):
        """A cover is 1400 pixels at least, and a form is not."""
        row = self.row()
        row.line.setText(self.a_picture(size=1400))
        self.assertEqual(max(row.artwork.pixmap().width(),
                             row.artwork.pixmap().height()),
                         row.PREVIEW)

    def test_a_path_that_is_not_a_picture_draws_nothing(self):
        """Not a broken-image mark: a field nobody has filled in yet is not
        an error."""
        row = self.row()
        row.line.setText(os.path.join(self.tmp, "nowhere.png"))
        self.assertTrue(row.artwork.isHidden())

    def test_and_what_was_there_goes_away_again(self):
        row = self.row()
        row.line.setText(self.a_picture())
        row.line.setText("")
        self.assertTrue(row.artwork.isHidden())

    def test_a_value_already_in_the_show_is_drawn_when_the_form_opens(self):
        """Which is the case that matters: the artwork was picked last week."""
        page = self.editor()
        page.show_fields([F.FieldDef(key="image", target=F.SHOW,
                                     type="image")],
                         {"image": self.a_picture()})
        self.assertFalse(page._controls["image"].artwork.isHidden())

    def test_its_real_size_is_within_reach(self):
        """A directory refuses a cover under 1400 pixels, and a picture
        scaled to fit a form says nothing about how big it is."""
        row = self.row()
        row.line.setText(self.a_picture(size=64))
        self.assertIn("64", row.artwork.toolTip())


class TestTakingAFileBackOut(EditorTestCase):
    """Browse can only ever put a path in.

    Taking one out meant selecting the line and deleting it by hand, which
    works and which nothing on screen says -- so a cover picked by mistake
    looked permanent.
    """

    def a_picture(self, name: str = "cover.png") -> str:
        from PySide6.QtGui import QImage, QColor

        picture = QImage(40, 40, QImage.Format.Format_RGB32)
        picture.fill(QColor("tomato"))
        where = os.path.join(self.tmp, name)
        self.assertTrue(picture.save(where))
        return where

    def form(self, value=None):
        page = self.editor()
        page.show_fields([F.FieldDef(key="image", target=F.SHOW,
                                     type="image")],
                         {} if value is None else {"image": value})
        return page, page._controls["image"]

    def test_it_empties_the_field(self):
        page, row = self.form(self.a_picture())
        row.forget.click()
        self.assertEqual(row.line.text(), "")

    def test_and_the_emptiness_is_saved(self):
        """Not merely cleared on screen: the show has to hear about it, or
        the old path comes back the next time the form is opened."""
        page, row = self.form(self.a_picture())
        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))
        row.forget.click()
        self.assertEqual(said, [("image", "")])

    def test_the_picture_goes_with_it(self):
        page, row = self.form(self.a_picture())
        self.assertFalse(row.artwork.isHidden())
        row.forget.click()
        self.assertTrue(row.artwork.isHidden())

    def test_the_file_itself_is_left_alone(self):
        """A form that deleted somebody's artwork would be a form nobody
        dared use."""
        where = self.a_picture()
        page, row = self.form(where)
        row.forget.click()
        self.assertTrue(os.path.isfile(where))

    def test_it_is_off_while_there_is_nothing_to_take_out(self):
        page, row = self.form()
        self.assertFalse(row.forget.isEnabled())
        row.line.setText(self.a_picture())
        self.assertTrue(row.forget.isEnabled())
        row.forget.click()
        self.assertFalse(row.forget.isEnabled())

    def test_it_carries_a_mark_and_says_what_it_does(self):
        page, row = self.form()
        self.assertEqual(row.forget.property("icon_name"), "remove")
        self.assertEqual(row.forget.toolTip(), i18n.t("fields.forget"))


class TestReadingAndWriting(EditorTestCase):
    def test_values_are_shown(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW),
                         {"title": "My Show", "explicit": True})
        self.assertEqual(page._controls["title"].text(), "My Show")
        self.assertTrue(page._controls["explicit"].isChecked())

    def test_editing_one_reports_it(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))

        page._controls["title"].setText("Typed")
        page._controls["title"].editingFinished.emit()

        self.assertEqual(said, [("title", "Typed")])

    def test_a_list_is_split_on_commas(self):
        """A list with no vocabulary behind it -- `podcast:person` -- is
        still typed, with commas between."""
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.EPISODE), {})
        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))

        page._controls["person"].setText("Camille Roux, Jo Blum ,  ")
        page._controls["person"].editingFinished.emit()

        self.assertEqual(said, [("person", ["Camille Roux", "Jo Blum"])])

    def test_a_list_comes_back_as_text(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.EPISODE),
                         {"person": ["Camille Roux", "Jo Blum"]})
        self.assertEqual(page._controls["person"].text(),
                         "Camille Roux, Jo Blum")

    def test_the_categories_are_apples_own(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        picker = page._controls["category"]
        offered = [picker.boxes[0].itemData(at)
                   for at in range(picker.boxes[0].count())]
        self.assertEqual(offered[0], "", "nothing chosen must be an option")
        self.assertEqual(offered[1:], list(F.APPLE_CATEGORIES))
        self.assertIn("Arts > Books", offered)
        self.assertEqual(len(picker.boxes), F.CATEGORY_LIMIT,
                         "Apple reads three")

    def test_the_categories_a_show_has_are_shown_and_reported_back(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW),
                         {"category": ["Technology", "Arts > Books"]})
        picker = page._controls["category"]
        self.assertEqual(picker.values(), ["Technology", "Arts > Books"])

        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))
        picker.boxes[2].setCurrentIndex(
            picker.boxes[2].findData("Society & Culture"))
        self.assertEqual(
            said, [("category",
                    ["Technology", "Arts > Books", "Society & Culture"])])

    def test_a_category_nobody_ships_is_kept_rather_than_dropped(self):
        """A show imported from somebody else's feed is not a show to edit
        quietly: filling in a form must not delete what is in it."""
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW),
                         {"category": ["Shortwave"]})
        self.assertEqual(page._controls["category"].values(), ["Shortwave"])

    def test_filling_the_form_does_not_report_it_as_an_edit(self):
        """Filling the form from the show must not look like the user typing,
        or opening the page would write every field back."""
        page = self.editor()
        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))
        page.show_fields(self.show.catalogue.for_target(F.SHOW),
                         {"title": "From the show"})
        self.assertEqual(said, [])
        self.assertEqual(page._controls["title"].text(), "From the show")

    def test_it_asks_for_its_own_contents(self):
        """`refresh` is the only way the form is filled, so the launcher hands
        it a way to ask rather than pushing the answer in."""
        page = self.editor()
        asked = []

        def fields():
            asked.append(True)
            return self.show.catalogue.for_target(F.SHOW), {"title": "Asked"}

        page.fields_from = fields
        page.refresh()
        self.assertEqual(len(asked), 1)
        self.assertEqual(page._controls["title"].text(), "Asked")

    def test_and_refreshing_without_a_way_to_ask_is_not_an_error(self):
        """The page exists before a show is open."""
        self.editor().refresh()


class TestABoolFieldCanBeClicked(EditorTestCase):
    """The control was stretched across the card -- 806 pixels wide -- while
    Qt worked its clickable area out from the box and the words: 112 of them.
    Seven eighths of what looked like the control did nothing, in five fields
    across the two forms, and `setChecked` in a test could not tell."""

    def box(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QHBoxLayout, QWidget

        from podlibre.ui.screens import CheckBox

        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        box = page._controls["explicit"]
        self.assertIsInstance(box, CheckBox)
        # Stretched the way a form stretches it, and then some.
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        QHBoxLayout(holder).addWidget(box)
        holder.resize(800, 40)
        holder.show()
        QApplication.processEvents()
        return page, box

    def test_a_click_in_the_middle_of_it_toggles_it(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        page, box = self.box()
        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))
        QTest.mouseClick(box, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        self.assertTrue(box.isChecked(), "a click in the middle did nothing")
        self.assertEqual(said, [("explicit", True)])

    def test_and_so_does_one_at_its_right_edge(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        _page, box = self.box()
        QTest.mouseClick(box, Qt.MouseButton.LeftButton,
                         pos=QPoint(box.width() - 3, box.height() // 2))
        QApplication.processEvents()
        self.assertTrue(box.isChecked())


class TestWhatMustBeFilledIn(EditorTestCase):
    """A feed a directory will refuse says so while there is time to fix it."""

    def marks(self, page):
        """What each drawn asterisk is drawn beside: a label's words, or a
        control.

        The mark goes in a holder with the thing it belongs to, so what it
        marks is its neighbour rather than whatever happens to be nearby.
        """
        beside = []
        for mark in page.findChildren(QLabel, "RequiredMark"):
            neighbour = mark.parentWidget().layout().itemAt(0).widget()
            beside.append(neighbour.text() if isinstance(neighbour, QLabel)
                          else neighbour)
        return beside

    def test_a_required_field_is_marked(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        # Everything Apple refuses a feed without, bar the explicit mark,
        # which is a checkbox and carries its own label.
        self.assertEqual(
            {m for m in self.marks(page) if isinstance(m, str)},
            {"Title", "Description", "Language", "Artwork", "Categories"})

    def test_a_field_nothing_demands_is_not_marked(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        self.assertNotIn("Copyright", self.marks(page))
        self.assertNotIn("Link", self.marks(page))

    def test_a_required_checkbox_is_marked_beside_the_box(self):
        """Its label is inside the control, so the mark cannot go above it."""
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        self.assertIn(page._controls["explicit"], self.marks(page))

    def test_the_mark_says_what_it_means_in_words(self):
        """Red alone is not a message everyone receives."""
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        marks = page.findChildren(QLabel, "RequiredMark")
        self.assertTrue(marks)
        self.assertEqual({m.toolTip() for m in marks}, {"Required"})

    def test_an_episode_must_have_a_title(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.EPISODE), {})
        self.assertEqual([m for m in self.marks(page) if isinstance(m, str)],
                         ["Title"])

    def test_marking_one_does_not_cost_it_its_control(self):
        """The holder is drawn around the control, not instead of it."""
        page = self.editor()
        definitions = self.show.catalogue.for_target(F.SHOW)
        page.show_fields(definitions, {"title": "Ondes Courtes"})
        self.assertEqual(page._controls["title"].text(), "Ondes Courtes")
        self.assertTrue(page._controls["explicit"].isVisibleTo(page))


class TestItsLabels(EditorTestCase):
    def test_a_shipped_field_is_named_in_words(self):
        definition = self.show.catalogue.require(F.SHOW, "owner_email")
        self.assertEqual(label_for(definition), "Owner email")

    def test_a_plugin_field_with_no_catalogue_is_still_legible(self):
        """Not `field.mood` down the side of the screen."""
        self.assertEqual(
            label_for(F.FieldDef(key="my_mood", target=F.SHOW,
                                 label_key="field.my_mood")),
            "My mood")


if __name__ == "__main__":
    unittest.main()
