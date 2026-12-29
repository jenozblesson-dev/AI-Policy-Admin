"""The client records are read, and never changed."""
import unittest
from datetime import date

from helpers import RECORDS
from app import records


class Records(unittest.TestCase):
    def test_all_clients_with_their_people_and_papers(self):
        clients = records.load(RECORDS)
        self.assertEqual(len(clients), 34)
        self.assertEqual(sum(len(c["people"]) for c in clients), 55)
        self.assertEqual(sum(len(c["papers"]) for c in clients), 146)

    def test_details_of_one_client(self):
        c = next(c for c in records.load(RECORDS) if c["id"] == "FW1022")
        self.assertEqual((c["kind"], c["regulated"], c["amount"], c["last_review"]), ("Company", False, 350000, date(2026, 8, 12)))
        self.assertEqual([p["share"] for p in c["people"]], [50, 25, 25])
        self.assertEqual(c["papers"][0]["expires"], date(2031, 5, 14))


if __name__ == "__main__":
    unittest.main()
