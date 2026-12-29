"""The numbers and lists that the fixed rules use, and a check that the library still has the same versions."""
import json
import re
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

import openpyxl
from pypdf import PdfReader

FILE = Path(__file__).resolve().parent.parent / "rules.json"
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def load():
    return json.loads(FILE.read_text(encoding="utf-8"))


_loaded = load()
TODAY = date.fromisoformat(_loaded["today"])


def value(name):
    return _loaded["rules"][name]["value"]


def version_of(file, number):
    """The version that a library document gives for itself. Returns None if it is not found."""
    if file.suffix == ".xlsx":
        book = openpyxl.load_workbook(file, read_only=True)
        try:
            for row in book["About"].iter_rows(values_only=True):
                if row[0] == "Version":
                    return str(row[1])
        finally:
            book.close()
        return None
    if file.suffix == ".docx":
        with zipfile.ZipFile(file) as word:
            root = ElementTree.fromstring(word.read("word/document.xml"))
        for row in root.iter(WORD + "tr"):
            cells = ["".join(t.text or "" for t in cell.iter(WORD + "t")).strip() for cell in row.iter(WORD + "tc")]
            if cells[0] == number:
                return cells[1]
        return None
    text = PdfReader(file).pages[0].extract_text()
    found = re.search(rf"\b{number}\s+(\d+)\s+\d{{1,2}} [A-Z][a-z]+ \d{{4}}", text)
    return found.group(1) if found else None


def problems(library):
    """One message for each document that is missing or has another version. No review may start then."""
    messages = []
    for number, document in load()["documents"].items():
        file = next(iter(sorted(Path(library).glob(f"{number} *"))), None)
        if file is None:
            messages.append(f"Rules need checking: document {number} was not found.")
            continue
        version = version_of(file, number)
        if version != document["version"]:
            messages.append(f"Rules need checking: document {number} is now version {version}.")
    return messages
