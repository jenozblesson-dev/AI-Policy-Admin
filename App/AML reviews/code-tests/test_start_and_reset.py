"""the double-click files."""
import socket
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from browser import AppTest
from easy_passwords import make_easy
from helpers import LIBRARY, LISTS, PROJECT, RECORDS
from app import accounts, main, reset, review, start
from app.store import Store

NOW = datetime(2027, 1, 4, 9, 30, 15)


class Start(unittest.TestCase):
    def go(self, already_open=False, ollama=True, serve=None):
        self.said, self.opened, self.ollama, self.running = [], [], [], already_open
        def serves():
            self.running = True
            while not self.opened:
                pass
        start.start(lambda: self.running, lambda: ollama, lambda: self.ollama.append(1), serve or serves, self.opened.append, 0.01, self.said.append)

    def test_the_sign_in_page_opens_when_the_app_is_ready(self):
        self.go()
        self.assertEqual((self.opened, self.ollama), ([start.ADDRESS], []))
        self.assertTrue(start.ADDRESS.endswith(f":{main.PORT}/sign-in"))

    def test_ollama_is_started_when_it_does_not_run(self):
        self.go(ollama=False)
        self.assertEqual(self.ollama, [1])

    def test_a_second_double_click_only_opens_the_page(self):
        self.go(already_open=True, serve=lambda: self.fail("a second app was started"))
        self.assertEqual(self.opened, [start.ADDRESS])

    def test_no_page_opens_when_the_app_cannot_start(self):
        self.go(serve=lambda: None)
        self.assertEqual(self.opened, [])

    def test_the_app_listens_only_on_this_laptop(self):  # TST-09: other devices get no page
        with mock.patch("app.main.uvicorn.run") as run, mock.patch("app.main.threading.Thread"), mock.patch("app.main.Store"), mock.patch("app.main.create_app"):
            main.serve()
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")


class OtherDevices(AppTest):
    def test_the_address_of_the_laptop_in_the_network_gives_no_page(self):
        port = int(self.address.rsplit(":", 1)[1])
        others = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}
        for address in others:
            with self.subTest(address=address), socket.socket() as s:
                s.settimeout(2)
                self.assertNotEqual(s.connect_ex((address, port)), 0)


class Reset(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.database = self.folder / "aml.db"
        self.source = review.Source(RECORDS, LISTS, PROJECT / "data", LIBRARY)
        store = Store(self.database)
        make_easy(accounts.Accounts(self.database), accounts.staff_list(main.STAFF))
        store.keep_judgement("FW1022", {"code": "words", "judgement": "Unclear", "reason": "A test.", "by": "Yara Beckford (amlanalyst)", "on": "2027-01-04", "amount": 1})
        store.open_review("FW1003", "Margaret Tilbrook", "Standard", None, "AML Analyst", "Waiting for decision")
        number = store.start_review("FW1003", "senioraml", {"client": "FW1003"})
        store.save_step(number, {"client": "FW1003"}, 8, "Report", "Fixed rules", {}, True)
        store.save_decision(number, 0, 0, {"client": "FW1003", "day": "2027-01-04", "choice": "Approve", "status": "Approved", "who": "A person", "reason": "A good reason.",
                                           "notes": {}, "rating": "Standard", "next_review": "2028-01-04", "record": "x", "matches": []})
        self.assertNotIn("FW1003", [r["client"] for r in store.work_list()])
        (self.folder / "new-client-papers" / "FW3001").mkdir(parents=True)
        (self.folder / "added-papers").mkdir()
        (self.folder / "added-papers" / "N0001 FW1002 Passport.pdf").write_bytes(b"a paper")
        (self.folder / "tests").mkdir()

    def test_all_clients_go_back_and_the_old_record_is_kept(self):  # TST-10
        old = reset.reset(self.database, self.source, NOW)
        store = Store(self.database)
        self.assertIn("FW1003", [r["client"] for r in store.work_list()])
        self.assertIsNone(store.last_review("FW1003", finished=False))
        self.assertEqual((store.closed(), store.record()), ({}, []))
        self.assertEqual(old, self.folder / "old" / "2027-01-04 09-30-15")
        before = Store(old / "aml.db")
        self.assertEqual([e["step"] for e in before.record("FW1003")], ["Review started", "Report", "Decision: Approve"])
        self.assertIsNone(before.first_changed_entry())
        self.assertEqual((old / "added-papers" / "N0001 FW1002 Passport.pdf").read_bytes(), b"a paper")
        self.assertFalse((self.folder / "added-papers").exists())
        self.assertTrue((old / "new-client-papers" / "FW3001").exists())
        self.assertFalse((self.folder / "new-client-papers").exists())
        self.assertTrue((self.folder / "tests").exists())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["aml.db", "old", "tests"])

    def test_people_can_still_sign_in_and_the_judgements_come_from_the_client_records_again(self):
        reset.reset(self.database, self.source, NOW)
        self.assertTrue(accounts.Accounts(self.database).sign_in("mlro", "mlro"))
        kept = Store(self.database).kept_judgement("FW1022")
        self.assertEqual((kept["judgement"], kept["by"]), ("Partly clear", "a person at the last review"))

    def test_nothing_happens_without_a_yes_or_while_the_app_is_open(self):
        before = self.database.read_bytes()
        with mock.patch.object(main, "DATABASE", self.database):
            for is_open, answer, words in ((True, "yes", reset.OPEN), (False, "no", "Nothing was changed."), (False, "", "Nothing was changed.")):
                said = []
                reset.main(lambda: is_open, lambda question: answer, said.append)
                self.assertIn(words, said)
        self.assertEqual(self.database.read_bytes(), before)
        self.assertFalse((self.folder / "old").exists())

    def test_a_yes_puts_everything_back(self):
        said = []
        with mock.patch.object(main, "DATABASE", self.database):
            reset.main(lambda: False, lambda question: " Yes ", said.append)
        self.assertIn("Done. The old record is in", said[-1])
        self.assertEqual(len(list((self.folder / "old").iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
