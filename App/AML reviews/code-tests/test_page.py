"""The page of all clients."""
import tempfile
import unittest

from helpers import LIBRARY, LISTS, RECORDS
from app import main


class Page(unittest.TestCase):
    def test_shows_each_client_with_its_problems(self):
        page = main.checks_page(RECORDS, LISTS, LIBRARY)
        self.assertEqual(page.count("<tr id="), 34)
        for text in ("Daniel Oduya: passport expired 30 August 2026", "A trust cannot hold a Stocks and Shares ISA.",
                     "Possible second record: FW1015", "Made-up data. Not for checking real people."):
            self.assertIn(text, page)

    def test_shows_the_names_on_the_lists(self):
        row = main.checks_page(RECORDS, LISTS, LIBRARY).split('<tr id="FW1006">')[1].split("</tr>")[0]
        self.assertIn("Viktor Dressen: possible match with S-001, Viktor Dressen (Sanctions)", row)
        self.assertIn("On hold. Send to the MLRO today", row)
        page = main.checks_page(RECORDS, LISTS, LIBRARY)
        self.assertIn("Celeste Vautrin: possible match with P-004, Celeste Vautrin (PEP). Daughter of P-003", page)

    def test_a_client_who_stops_at_step_1_is_not_screened(self):
        row = main.checks_page(RECORDS, LISTS, LIBRARY).split('<tr id="FW1028">')[1].split("</tr>")[0]
        self.assertEqual(row.count("Not checked"), 3)

    def test_staff_words_cannot_become_part_of_the_page(self):
        self.assertIn("Quillon Grandchildren&#x27;s Trust", main.checks_page(RECORDS, LISTS, LIBRARY))

    def test_no_check_runs_when_a_document_is_missing_or_new(self):  # RSK-05
        with tempfile.TemporaryDirectory() as empty:
            page = main.checks_page(RECORDS, LISTS, empty)
        self.assertIn("Rules need checking: document 17 was not found.", page)
        self.assertNotIn("FW1001", page)


if __name__ == "__main__":
    unittest.main()
