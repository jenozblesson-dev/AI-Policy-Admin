"""Two files in the form of the final sets, made from 10 practice sums and 10 practice requests. For the tests and for a rehearsal. The hidden files are never opened."""
from pathlib import Path

import openpyxl

TESTS = Path(__file__).resolve().parent.parent / "tests"
SUMS = ("S01", "S05", "S13", "S21", "S24", "S25", "S31", "S33", "S35", "S40")
REQUESTS = ("PR-02", "PR-05", "PR-08", "PR-12", "PR-15", "PR-18", "PR-19", "PR-24", "PR-28", "PR-30")


def make(folder):
    for name, sheet, chosen in (("sums", "Sums", SUMS), ("requests", "Requests", REQUESTS)):
        book = openpyxl.load_workbook(TESTS / f"practice-{name}.xlsx")
        for number in range(book[sheet].max_row, 1, -1):
            if book[sheet].cell(number, 1).value not in chosen:
                book[sheet].delete_rows(number)
        book.save(folder / f"final-{name}.xlsx")
