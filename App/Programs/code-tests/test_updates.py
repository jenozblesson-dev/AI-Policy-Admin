"""The news for the CRM: a few fixed texts, and never a sign of a stop."""
import json
import unittest

from fastapi.testclient import TestClient
from helpers import AppTest
from test_money_in import COMPANY, MoneyTest
from test_payments import LEADER, PR02, PR03, PR05

from app import main, updates

KEY = "a key that this test made, for the CRM"
REQUESTED, SENT, RECEIVED, CAME_BACK = "Withdrawal requested", "Payment sent", "Payment received", "Payment came back"


class UpdatesTest(AppTest, MoneyTest):
    crm_key = KEY

    def start(self):
        super().start()
        self.requests, self.approvals, self.payments = self.tool.requests, self.tool.approvals, self.tool.payments
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, crm_key=self.crm_key)
        self.door = TestClient(self.app)

    def ask(self, after="", key=KEY):
        return self.door.get(f"/link/updates{after}", headers={"Authorization": f"Bearer {key}"})

    def news(self, after=0):
        answer = self.ask(f"?after={after}")
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()["updates"]

    def lines(self):
        return [(one["client"], one["reference"], one["day"], one["update"]) for one in self.news()]


class WhatHappenedTest(UpdatesTest):
    def test_there_is_no_news_at_the_start(self):
        """The CRM has the requests and accounts of 2026 itself."""
        self.assertEqual(self.news(), [])

    def test_a_withdrawal_from_the_request_to_the_payment(self):
        number, payment = self.approved(PR02)
        self.assertEqual(self.lines(), [("FW2001", number, "2027-01-04", REQUESTED)])
        self.move(2027, 1, 5, 10)
        self.payments.sent(payment, "payments")
        found = self.news()
        self.assertEqual(found[1], {"number": 2, "client": "FW2001", "reference": number, "day": "2027-01-05", "update": SENT})
        self.assertEqual(self.news(1), found[1:])
        self.assertEqual(self.news(2), [])
        self.start()
        self.assertEqual(self.news(), found)

    def test_a_payment_that_came_back_and_the_next_one(self):
        number, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        self.payments.came_back(payment, "payments")
        self.assertEqual([line[3] for line in self.lines()], [REQUESTED, SENT, CAME_BACK])

    def test_a_request_without_a_known_client_is_no_news(self):
        self.enter(PR02, client_id=None)
        self.assertEqual(self.news(), [])

    def test_a_new_account_and_its_money(self):
        self.open_company()
        self.assertEqual(self.lines(), [("FW3001", COMPANY, "2027-01-04", "Account opened")])
        self.arrived(COMPANY, 5000, "Greyfold Pumps Ltd")
        self.assertEqual(self.lines()[1:], [("FW3001", COMPANY, "2027-01-04", RECEIVED)])

    def test_money_is_news_only_when_it_is_in_the_account(self):
        row = self.arrived("AC2001-1", 1000, "Gordon Blackmoor")["row"]
        self.assertEqual(self.news(), [])
        self.move(2027, 1, 6, 10)
        self.tool.money_in.use(row, *LEADER)
        self.assertEqual(self.lines(), [("FW2001", "AC2001-1", "2027-01-06", RECEIVED)])
        back = self.arrived("AC2001-1", 1000, "Gordon Blackmoor", again=True)["row"]
        self.tool.money_in.send_back(back, *LEADER)
        self.assertEqual(len(self.news()), 1)

    def test_an_account_that_was_taken_back(self):
        with self.tool.database.change() as db:
            self.tool.money_in.make_account(db, COMPANY, "FW3001", "Investment Account", "Steady", "2027-01-04", "from a test")
            db.execute("INSERT INTO new_accounts (application_id, opening, account) VALUES ('AP-0001', 1, ?)", [COMPANY])
        self.assertTrue(self.tool.new_clients.take_back({"application_id": "AP-0001", "opening": 1}))
        self.assertEqual([line[3] for line in self.lines()], ["Account opened", "Account taken back"])

    def test_only_five_fields_and_only_the_fixed_texts(self):
        self.payments.sent(self.approved(PR02)[1], "payments")
        self.arrived("AC2001-1", 1000, "Priya Nambiar")
        found = self.news()
        self.assertEqual({one["update"] for one in found}, {REQUESTED, SENT, RECEIVED})
        for one in found:
            self.assertEqual(list(one), ["number", "client", "reference", "day", "update"])
            self.assertIn(one["update"], updates.TEXTS)
        self.assertNotRegex(json.dumps(found), "2,?500|1,?000|Nambiar")


class TwinTest(UpdatesTest):
    """The same story with a stop and without one gives the same news, letter for letter."""
    def story(self, stop, start):
        """Everything that can happen while a payment does not leave. Without a stop, the payment waits for another reason."""
        self.setUp()
        if stop:
            self.tool.stops.set(start["client_id"], "mlro", payments=True, charges=False)
        number, seen = self.enter(start), []
        seen.append(self.ask("?after=0").content)
        if not stop:
            self.approvals.approve(number, *LEADER)
        seen.append(self.ask("?after=0").content)
        account = self.requests.one(number)["account"]
        self.arrived(account, 1000, self.tool.crm.client(start["client_id"])["main_contact"])
        seen.append(self.ask("?after=0").content)
        for day in (5, 8, 29):
            self.move(2027, 1, day, 10)
            seen.append(self.ask("?after=0").content)
        return seen

    def test_a_stopped_request_looks_like_one_that_waits(self):
        for start in (PR02, PR03, PR05):
            with self.subTest(client=start["client_id"]):
                self.assertEqual(self.story(True, start), self.story(False, start))

    def test_a_stop_and_its_end_are_no_news(self):
        number = self.enter(PR02)
        before = self.ask().content
        for on in (True, False):
            self.tool.stops.set("FW2001", "mlro", payments=on, charges=on)
            self.tool.run()
            self.assertEqual(self.ask().content, before)
        self.assertEqual(self.stage(number), "Ready to approve")

    def test_the_payment_that_a_stop_catches_after_the_approval(self):
        number, payment = self.approved(PR02)
        before = self.ask().content
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        with self.assertRaises(Exception):
            self.payments.sent(payment, "payments")
        self.assertEqual(self.ask().content, before)


class LockTest(UpdatesTest):
    def test_only_the_key_of_the_crm(self):
        self.enter(PR02)
        for key in ("", "None", "wrong", KEY[1:]):
            answer = self.ask(key=key)
            self.assertEqual((answer.status_code, answer.json()), (401, {"error": "no key"}))
        self.assertEqual(self.sign_in("mlro").get("/link/updates").status_code, 401)
        self.assertEqual(self.door.post("/link/updates").status_code, 405)

    def test_a_number_that_is_none(self):
        for after in ("?after=x", "?after=-1", "?after=99999999999999999999999"):
            self.assertEqual(self.ask(after).status_code, 422)


class NoKeyTest(UpdatesTest):
    crm_key = None

    def test_nothing_answers(self):
        for key in ("", "None", KEY):
            self.assertEqual(self.ask(key=key).status_code, 401)


if __name__ == "__main__":
    unittest.main()
