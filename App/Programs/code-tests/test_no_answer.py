"""RUN-04: the stand-in for the CRM does not answer. Nothing is approved or sent until it is back. The same for the stand-in for onboarding, which only new accounts need."""
import unittest

from helpers import AppTest, words
from pretend_model import PretendModel
from test_payments import HOLLIS, LEADER, PR02, PR04, PR05, PaymentTest

from app.bank import NotPossible
from app.reading import READ, TO_READ
from app.stand_in import NoAnswer

MESSAGE = "The CRM cannot be reached. Nothing is approved or sent until it is back."


class Silent:
    """The file of a stand-in is damaged inside, and as before afterwards."""
    def __init__(self, file):
        self.file = file

    def __enter__(self):
        self.held = self.file.read_bytes()
        self.file.write_bytes(b"This is not the file of a stand-in. " * 200)

    def __exit__(self, *problem):
        self.file.write_bytes(self.held)


class NoAnswerTest(PaymentTest):
    MESSAGE = MESSAGE

    def silent(self, tool="crm"):
        return Silent(self.folder / f"{tool}-stand-in.sqlite")

    def everything(self):
        """All that could change when something was approved or sent."""
        return {table: self.tool.database.rows(f"SELECT * FROM {table}") for table in ("lines", "requests", "approvals", "payments", "messages", "money_in", "other_charges", "monthly_charges", "record")}

    def refused_and_nothing_changed(self, work, *values):
        before = self.everything()
        with self.silent(), self.assertRaisesRegex((NoAnswer, NotPossible), self.MESSAGE):
            work(*values)
        self.assertEqual(self.everything(), before)

    def test_nothing_is_approved(self):
        number = self.enter(PR02)
        self.refused_and_nothing_changed(self.approvals.approve, number, *LEADER)
        self.assertEqual(self.approvals.approve(number, *LEADER), "P-0001")

    def test_no_second_approval(self):
        number, payment = self.approved(PR04)
        self.assertIsNone(payment)
        self.refused_and_nothing_changed(self.approvals.approve, number, *HOLLIS)

    def test_nothing_is_sent(self):
        _, payment = self.approved(PR02)
        self.refused_and_nothing_changed(self.payments.sent, payment, "payments")
        self.payments.sent(payment, "payments")

    def test_no_charge_is_released(self):
        run = self.tool.runs.waiting()[0]
        self.refused_and_nothing_changed(self.tool.runs.release, run["row"], *HOLLIS)

    def test_no_other_charge_is_released(self):
        self.tool.other_charges.paper_statements("AC1002-1", "service", "By phone today")
        charge = self.tool.other_charges.waiting()[0]
        self.refused_and_nothing_changed(self.tool.other_charges.release, charge["row"], *HOLLIS)

    def test_no_message_goes_out_and_none_is_lost(self):
        """The CRM stops after the request got its client, and before the message."""
        with self.silent():
            number = self.enter(PR02)
            self.tool.run()
            self.assertEqual(self.tool.messages.all(), [])
        self.tool.run()
        self.assertEqual([row["kind"] for row in self.tool.messages.all(request=number)], ["N1"])

    def test_the_prices_and_the_check_of_the_book_go_on(self):
        with self.silent():
            self.move(2027, 1, 5, 9)
        self.assertEqual({row["job"] for row in self.tool.database.rows("SELECT * FROM jobs WHERE day = '2027-01-05'")}, {"Load the prices", "Check the money book"})
        self.assertTrue(self.tool.checks.last()["money_may_move"])

    def test_what_waited_goes_on_when_it_is_back(self):
        self.tool.onboarding.add("FW1002", "Investment Account", "2027-01-04", "Steady", 5000, None)
        with self.silent():
            self.tool.run()
        accounts = len(self.book.accounts())
        self.tool.run()
        self.assertEqual(len(self.book.accounts()), accounts + 1)

    def test_a_text_waits_for_the_ai(self):
        model = PretendModel()
        self.start(model=model)
        with self.silent():
            number = self.tool.reading.arrive("service", "Please send 2500 pounds from my ISA. Priya Nambiar", "email", "priya.nambiar@mail.example")
            self.tool.reading.look()
        self.assertEqual((self.tool.reading.of(number)["state"], model.asked), (TO_READ, []))
        self.tool.reading.look()
        self.assertEqual(self.tool.reading.of(number)["state"], READ)

    def test_the_tool_opens_without_an_answer(self):
        number = self.enter(PR02)
        with self.silent():
            self.start()
            with self.assertRaisesRegex((NoAnswer, NotPossible), self.MESSAGE):
                self.approvals.approve(number, *LEADER)
        self.approvals.approve(number, *LEADER)

    def test_onboarding_does_not_answer(self):
        """Only new accounts wait for it. Every other client can be paid."""
        self.tool.onboarding.add("FW1002", "Investment Account", "2027-01-04", "Steady", 5000, None)
        accounts = len(self.book.accounts())
        with self.silent("onboarding"):
            number, payment = self.approved(PR02)
            self.payments.sent(payment, "payments")
            self.tool.run()
            self.assertEqual({row["kind"] for row in self.tool.messages.all(request=number)}, {"N1", "N4"})
        self.assertEqual(len(self.book.accounts()), accounts)
        self.tool.run()
        self.assertEqual(len(self.book.accounts()), accounts + 1)


class NoAnswerPagesTest(AppTest):
    MESSAGE = MESSAGE

    def silent(self):
        return Silent(self.folder / "crm-stand-in.sqlite")

    def test_run04_the_team_leader_sees_the_message(self):
        number = self.tool.requests.enter("service", **PR05)
        leader = self.sign_in("teamleader")
        with self.silent():
            answer = leader.post(f"/requests/{number}/approve")
        self.assertIn(self.MESSAGE, words(answer))
        self.assertNotEqual(answer.status_code, 200)
        self.assertEqual(self.tool.payments.of_request(number), [])

    def test_every_page_opens_and_says_it_or_does_not_need_it(self):
        number = self.tool.requests.enter("service", **PR02)
        for name in ("service", "teamleader", "headservice", "payments", "headcompliance", "mlro", "newbusiness"):
            browser = self.sign_in(name)
            with self.silent():
                home = browser.get("/")
                self.assertEqual(home.status_code, 200, name)
                self.assertIn(self.MESSAGE, words(home), name)
                for address in ("/requests", "/approvals", "/payments", "/charges", "/mistakes", "/accounts", "/stops", "/record", "/done", "/tests", f"/requests/{number}"):
                    answer = browser.get(address)
                    self.assertIn(answer.status_code, (200, 403, 404, 503), (name, address))
                    if answer.status_code == 503:
                        self.assertIn(self.MESSAGE, words(answer), (name, address))
                        self.assertIn("Sign out", words(answer))

    def test_no_message_on_a_normal_day(self):
        self.assertNotIn(self.MESSAGE, words(self.sign_in("teamleader").get("/")))

    def test_a_new_request_is_not_lost_in_silence(self):
        """The form says that nothing was saved, so nobody thinks that the request is there."""
        before = len(self.tool.requests.all())
        with self.silent():
            answer = self.sign_in("service").post("/requests/new", data={"client": "FW2001", "asker": "Priya Nambiar", "how": "phone", "amount": "2500", "words": "2500 from the ISA"})
        self.assertIn(self.MESSAGE, words(answer))
        self.assertEqual(len(self.tool.requests.all()), before)


if __name__ == "__main__":
    unittest.main()
