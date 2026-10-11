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
                               QComboBox, QLineEdit, QPlainTextEdit,
                               QSpinBox, QDateEdit)

from PySide6.QtWidgets import QApplication                    # noqa: E402

from podlibre import fields as F, i18n                        # noqa: E402
from podlibre.show import Show                                # noqa: E402
from podlibre.ui.fields_editor import (FieldsEditor,          # noqa: E402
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
            definition = F.FieldDef(key=f"a_{kind}", target=F.SHOW, type=kind,
                                    choices=("one", "two"))
            self.assertIsInstance(page._control(definition), widget, kind)

    def test_every_type_in_the_vocabulary_is_handled(self):
        """A new type with no control would silently become a text box."""
        page = self.editor()
        for kind in F.TYPES:
            definition = F.FieldDef(key=f"a_{kind}", target=F.SHOW, type=kind,
                                    choices=("one", "two"))
            self.assertIsNotNone(page._control(definition), kind)
        self.assertEqual(set(F.TYPES) - set(self.WANTED) - {"image"}, set(),
                         "a type exists that this test does not cover")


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
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW), {})
        said = []
        page.edited.connect(lambda key, value: said.append((key, value)))

        page._controls["category"].setText("Technology, News ,  Arts")
        page._controls["category"].editingFinished.emit()

        self.assertEqual(said, [("category", ["Technology", "News", "Arts"])])

    def test_a_list_comes_back_as_text(self):
        page = self.editor()
        page.show_fields(self.show.catalogue.for_target(F.SHOW),
                         {"category": ["Technology", "News"]})
        self.assertEqual(page._controls["category"].text(), "Technology, News")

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
