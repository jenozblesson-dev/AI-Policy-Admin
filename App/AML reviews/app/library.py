"""Finds exact lines in the company library, so that the report can quote the rule behind a finding."""
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import openpyxl
from pypdf import PdfReader

from app import rules
from app.rules import WORD


def _words(element):
    return "".join(t.text or "" for t in element.iter(WORD + "t")).strip()


def _docx(file):
    with zipfile.ZipFile(file) as word:
        body = ElementTree.fromstring(word.read("word/document.xml"))[0]
    lines = []
    for block in body:
        if block.tag == WORD + "tbl":
            lines += [" | ".join(_words(cell) for cell in row.iter(WORD + "tc")) for row in block.iter(WORD + "tr")]
        else:
            lines += [text for p in block.iter(WORD + "p") for text in re.split(r"(?<=[.?!])\s+", _words(p))]
    return lines


def _xlsx(file):
    book = openpyxl.load_workbook(file, read_only=True)
    try:
        return [" | ".join(str(c) for c in row if c is not None) for sheet in book for row in sheet.iter_rows(values_only=True)]
    finally:
        book.close()


def _pdf(file):
    text = " ".join(" ".join(page.extract_text() for page in PdfReader(file).pages).split())
    return re.split(r"(?<=[.?!])\s+|\s*[•\uf0b7]\s*", text)


class Library:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._lines = {}

    def _file(self, number):
        return next(iter(self.folder.glob(f"{number} *")))

    def lines(self, number):
        """Each row of a table, and each sentence of the text. The cells of a row have | between them."""
        if number not in self._lines:
            file = self._file(number)
            self._lines[number] = [line for line in {".docx": _docx, ".xlsx": _xlsx, ".pdf": _pdf}[file.suffix](file) if line]
        return self._lines[number]

    def quote(self, number, *parts):
        """Evidence: the first line of the document that has all these words."""
        line = next((x for x in self.lines(number) if all(p in x for p in parts)), None)
        if line is None:
            raise LookupError(f"document {number} has no line with {parts}")
        return {"source": "document", "number": number, "file": self._file(number).name, "line": line, "version": rules.load()["documents"][number]["version"]}
