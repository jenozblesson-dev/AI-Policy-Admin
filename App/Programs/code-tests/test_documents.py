"""Finished files for the page "My documents" of the client portal. Today only the confirmation of a payment."""
import io
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from helpers import AppTest, pounds
from pypdf import PdfReader
from test_messages import SENT, WAITS, MessageTest
from test_payments import PR02, PR05

from app import documents, main

KEY = "a key that this test made, for the portal"
OLDER = {"client_id": "FW2002", "asker": "Leonard Ashcombe", "words": "1500", "amount": pounds(1500), "identity_passed": True, "wise": True, "tax_told": True, "other_pension": "No"}


def words_of(content):
    return " ".join(" ".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages).split())


class DocumentTest(AppTest, MessageTest):
    portal_key = KEY

    def start(self):
        super().start()
        self.requests, self.approvals, self.payments, self.messages = self.tool.requests, self.tool.approvals, self.tool.payments, self.tool.messages
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, portal_key=self.portal_key)
        self.door = TestClient(self.app)

    def ask(self, address="", key=KEY):
        return self.door.get(f"/link/documents{address}", headers={"Authorization": f"Bearer {key}"})

    def list(self):
        return self.ask().json()["documents"]

    def paid(self, start=PR02):
        number, payment = self.approved(start)
        self.payments.sent(payment, "payments")
        self.tool.run()
        return number


class ConfirmationTest(DocumentTest):
    def test_a_sent_payment_gives_one_file_with_the_words_of_the_message(self):
        number, payment = self.approved(PR05)
        self.tool.run()
        self.assertEqual(self.list(), [])  # approved is not sent
        self.payments.sent(payment, "payments")
        self.tool.run()
        self.tool.run()
        one, = self.list()
        account = self.requests.one(number)["account"]
        self.assertEqual(one, {"document_id": "D-0001", "client_id": "FW1009", "account": account, "kind": "Payment confirmation", "made_on": "2027-01-04"})
        file = self.ask("/D-0001")
        self.assertEqual((file.status_code, file.headers["content-type"]), (200, "application/pdf"))
        found, message = words_of(file.content), self.one(number, "N4")["words"]
        for part in message.split("\n\n"):
            self.assertIn(part, found)
        self.assertIn("Fernhaven Wealth", found)
        self.assertIn("Made-up company", found)

    def test_a_file_never_changes_under_its_number(self):
        self.paid()
        before = self.ask("/D-0001").content
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE clients SET main_contact = 'Another Name' WHERE client_id = 'FW2001'")
        self.start()
        self.tool.run()
        self.assertEqual(self.ask("/D-0001").content, before)
        self.assertEqual(len(self.list()), 1)

    def test_no_file_and_no_sign_while_a_person_has_to_write(self):
        self.crm("UPDATE clients SET email = NULL WHERE client_id = 'FW2001'")
        number = self.paid()
        message = self.one(number, "N4")
        self.assertEqual((message["state"], self.ask().json()), (WAITS, {"documents": []}))
        self.messages.by_a_person(message["row"], "service")
        self.tool.run()
        self.assertEqual(self.ask().json(), {"documents": []})
        self.assertEqual(self.ask("/D-0001").status_code, 404)

    def test_other_messages_make_no_file(self):
        self.assertEqual(self.one(self.enter(PR02), "N1")["state"], SENT)
        self.assertEqual(self.list(), [])
        self.assertEqual(list(documents.KINDS.values()), ["Payment confirmation"])

    def test_large_print_is_larger(self):
        self.paid(OLDER)
        self.paid(PR02)
        sizes = []
        for one in ("/D-0001", "/D-0002"):
            found = []
            PdfReader(io.BytesIO(self.ask(one).content)).pages[0].extract_text(visitor_text=lambda text, cm, tm, font, size: found.append(size) if "pounds" in text else None)
            sizes.append(max(found))
        self.assertGreaterEqual(sizes[0], 16)
        self.assertLess(sizes[1], 14)

    def test_the_same_with_and_without_a_stop(self):
        """A stop that comes after the payment changes nothing here."""
        number, payment = self.approved(PR02)
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        with patch.object(type(self.tool.payments), "on_hold", return_value=None):
            self.payments.sent(payment, "payments")
        self.tool.run()
        self.assertEqual([one["client_id"] for one in self.list()], ["FW2001"])

    def test_a_file_that_was_missed_comes_with_the_next_run(self):
        with patch.object(documents, "pdf", side_effect=RuntimeError("a name")), self.assertLogs(level="ERROR") as log:
            self.paid()
        self.assertNotIn("a name", f"{log.output}")
        self.assertEqual(self.list(), [])
        self.tool.run()
        self.assertEqual(len(self.list()), 1)
        self.assertEqual(len(self.messages.all(kind="N4")), 1)


class PortalLockTest(DocumentTest):
    def test_only_the_key_of_the_portal_opens_it(self):
        self.paid()
        for key in ("", "None", "wrong", KEY[:-1]):
            for address in ("", "/D-0001", "/D-0009"):
                self.assertEqual(self.ask(address, key).status_code, 401)
        self.assertEqual(self.sign_in("service").get("/link/documents").status_code, 401)

    def test_what_is_not_there(self):
        self.paid()
        for one in ("/D-0002", "/1", "/d-0001", "/D-0001x", "/D-0001%0A"):
            self.assertEqual(self.ask(one).status_code, 404)


class NoPortalKeyTest(DocumentTest):
    portal_key = None

    def test_nothing_answers(self):
        for key in ("", "None", KEY):
            self.assertEqual(self.ask(key=key).status_code, 401)


if __name__ == "__main__":
    unittest.main()
