"""RSK-05: no review starts when a library document has a new version."""
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

import openpyxl
from helpers import LIBRARY
from app import rules


class RulesFile(unittest.TestCase):
    def test_versions_in_the_library_match_the_rules_file(self):
        self.assertEqual(rules.problems(LIBRARY), [])

    def test_every_number_names_its_document_section_and_version(self):
        for name, rule in rules.load()["rules"].items():
            for part in ("document", "section", "version"):
                self.assertTrue(rule.get(part), f"{name} has no {part}")


class ChangedLibrary(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        for number in rules.load()["documents"]:
            for file in LIBRARY.glob(f"{number} *"):
                shutil.copy(file, self.folder)

    def test_new_version_of_a_spreadsheet(self):  # C17
        file = next(self.folder.glob("17 *"))
        book = openpyxl.load_workbook(file)
        for row in book["About"].iter_rows():
            if row[0].value == "Version":
                row[1].value = "8"
        book.save(file)
        self.assertEqual(rules.problems(self.folder), ["Rules need checking: document 17 is now version 8."])

    def test_new_version_of_a_word_document(self):
        file = next(self.folder.glob("26 *"))
        with zipfile.ZipFile(file) as old:
            parts = {n: old.read(n) for n in old.namelist()}
        text = parts["word/document.xml"].decode("utf-8")
        cells = text.index(">26<")
        parts["word/document.xml"] = (text[:cells] + text[cells:].replace(">3<", ">4<", 1)).encode("utf-8")
        with zipfile.ZipFile(file, "w") as new:
            for name, content in parts.items():
                new.writestr(name, content)
        self.assertEqual(rules.problems(self.folder), ["Rules need checking: document 26 is now version 4."])

    def test_missing_document(self):
        next(self.folder.glob("16 *")).unlink()
        self.assertEqual(rules.problems(self.folder), ["Rules need checking: document 16 was not found."])


if __name__ == "__main__":
    unittest.main()
