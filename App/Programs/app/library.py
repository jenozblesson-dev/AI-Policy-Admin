"""Compares the versions of the company documents with rules.json. When a document has a new version, nobody approves or charges anything
until a person has checked the rules. The versions are read in the same way as in the AML agent."""
import re
import zipfile
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

import openpyxl
from pypdf import PdfReader

from app import refusals
from app.rules import DOCUMENTS, text

PROJECT = Path(__file__).resolve().parent.parent
SHARED, OWN_COPY = PROJECT.parent / "Shared" / "Library", PROJECT / "library-copy"
ONLY_A_PHONE_LIST = "02"  # it gives the extension of the MLRO and no rule about money, so a new version does not stop the work
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def version_of(file):
    """The version that a document gives for itself, or None."""
    return _read(file, file.stat().st_mtime_ns)


@lru_cache(maxsize=200)
def _read(file, changed):
    number = file.name[:2]
    if file.suffix == ".xlsx":
        book = openpyxl.load_workbook(file, read_only=True)
        try:
            return next((str(row[1]) for row in book["About"].iter_rows(values_only=True) if row[0] == "Version"), None)
        finally:
            book.close()
    if file.suffix == ".docx":
        with zipfile.ZipFile(file) as word:
            root = ElementTree.fromstring(word.read("word/document.xml"))
        for row in root.iter(WORD + "tr"):
            cells = ["".join(text.text or "" for text in cell.iter(WORD + "t")).strip() for cell in row.iter(WORD + "tc")]
            if cells[0] == number:
                return cells[1]
        return None
    found = re.search(rf"\b{number}\s+(\d+)\s+\d{{1,2}} [A-Z][a-z]+ \d{{4}}", PdfReader(file).pages[0].extract_text())
    return found[1] if found else None


class Library:
    def __init__(self, folder=None):
        self.folder = folder or (OWN_COPY if OWN_COPY.exists() else SHARED)

    def version(self, number):
        """The version of a document that a rule comes from. For one that rules.json does not name, what the document says itself, or None."""
        return DOCUMENTS.get(number) or (version_of(file) if (file := self._file(number)) else None)

    def _file(self, number):
        found = next(iter(sorted(self.folder.glob(f"{number} *"))), None)
        if not found:  # glob says nothing about a folder that the computer refuses
            try:
                next(self.folder.iterdir(), None)
            except OSError as problem:
                refusals.note(refusals.FILE, problem)
        return found

    def problem(self, day):
        """The message when a document that the rules use is missing or has another version, or None."""
        found = []
        for number, version in sorted(DOCUMENTS.items()):
            if number == ONLY_A_PHONE_LIST:
                continue
            file = self._file(number)
            if not file:
                found.append(f"document {number} was not found")
            elif version_of(file) != version:
                found.append(f"document {number} is now version {version_of(file)}")
        return text("rules_changed", day, found=", ".join(found)) if found else None
