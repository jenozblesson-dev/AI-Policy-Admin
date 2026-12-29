"""X45 and X47: nobody outside the AML team can see from a charge, or from the word for the client, that somebody was stopped."""
import unittest
from datetime import datetime
from unittest.mock import patch

from helpers import AppTest, pounds, words
from test_payments import HOLLIS, LEADER, PR02, PR04, PR05, PaymentTest

from app import ten_checks
from app.database import NotPossible
from app.requests import CAME_BACK, CLIENT_SEES, HOW, HOW_WORDS
from app.rules import TEXTS, RulesMissing
from app.ten_checks import CONFIRMED

NUMBER, CLIENT = "AC1002-1", "FW1002"


class ChargesTest(AppTest):
    def stop(self, charges=True):
        self.tool.stops.set(CLIENT, "mlro", payments=charges, charges=charges)

    def pages(self, *addresses, name="payments"):
        browser = self.sign_in(name)
        return [words(browser.get(address)) for address in addresses]

    def test_x45_the_run_always_shows_all_accounts(self):
        before = self.pages("/charges", f"/accounts/{NUMBER}", "/")
        self.assertIn("Release 38 charges", before[0])
        self.stop()
        self.assertEqual(self.pages("/charges", f"/accounts/{NUMBER}", "/"), before)
        run, = self.tool.runs.waiting()
        self.assertEqual([check.problem for check in self.tool.runs.checks(run)], [None] * 5)
        total = self.tool.runs.total(run)
        self.tool.runs.release(run["row"], *HOLLIS)
        self.assertNotIn(NUMBER, self.book.pots("charges"))
        self.assertEqual(len(self.book.pots("charges")), 37)
        self.assertEqual(self.tool.runs.total(self.tool.runs.all()[0]), total)
        self.assertIn("38 charges for December 2026", self.tool.jobs.lines()[-1]["lines"]["What it suggested"])

    def test_x45_after_the_release_no_account_shows_an_open_month(self):
        self.stop()
        self.tool.runs.release(1, *HOLLIS)
        mine, other = self.pages(f"/accounts/{NUMBER}", "/accounts/AC1001-1")
        self.assertNotIn("not taken yet", mine)
        self.assertNotIn("not taken yet", other)
        self.assertIn("This is what was prepared. What was really taken is in the money book.", self.pages("/charges")[0])
        self.stop(False)
        self.assertNotIn("not taken yet", self.pages(f"/accounts/{NUMBER}")[0])

    def test_x45_only_the_page_stops_lists_what_was_left_out(self):
        self.stop()
        self.assertNotIn("Charges that were left out", self.pages("/stops", name="mlro")[0])
        self.tool.runs.release(1, *HOLLIS)
        page = self.pages("/stops", name="mlro")[0].split("Charges that were left out")[1]
        self.assertIn(NUMBER, page)
        self.assertIn("December 2026", page)
        self.stop(False)
        self.assertIn(NUMBER, self.pages("/stops", name="amlanalyst")[0])
        self.now = datetime(2027, 2, 1, 9)
        self.tool.run()
        self.tool.runs.release(2, *HOLLIS)
        self.assertEqual([(row["account"], row["what"]) for row in self.tool.runs.left_out()], [(NUMBER, "December 2026")])

    def test_x45_a_one_off_charge_is_released_like_every_other(self):
        for account in (NUMBER, "AC1003-1"):
            self.tool.other_charges.paper_statements(account, "service", "By phone on 4 January")
        payments, before = self.sign_in("payments"), self.pages("/charges", f"/accounts/{NUMBER}", "/")
        self.stop()
        self.assertEqual(self.pages("/charges", f"/accounts/{NUMBER}", "/"), before)
        for row in (1, 2):
            self.assertEqual(payments.post(f"/charges/other/{row}/release").status_code, 200)
        page = self.pages("/charges")[0]
        self.assertEqual(page.count("Released, 4 January 2027"), 2)
        self.assertNotIn("Taken,", page)
        self.assertEqual({number: pot for number, pot in self.book.pots("charges").items()}, {"AC1003-1": pounds(10)})
        self.assertNotIn("Paper statements", self.pages(f"/accounts/{NUMBER}")[0].split("What is happening")[0])
        self.assertEqual([line["lines"]["What the person decided"] for line in self.tool.jobs.lines()], ["Taken", "Taken"])
        stops = self.pages("/stops", name="mlro")[0].split("Charges that were left out")[1]
        self.assertIn("Paper statements", stops)
        self.tool.mistakes.look()
        self.assertEqual([row for row in self.tool.mistakes.all() if row["client_id"] == CLIENT], [])
        self.stop(False)
        with self.assertRaisesRegex(NotPossible, "already done"):
            self.tool.other_charges.release(1, *HOLLIS)
        self.assertIn("Paper statements", [charge.name for charge in self.tool.charges.open(NUMBER, self.now.date())])

    def test_x45_a_request_on_hold_shows_no_figures(self):
        self.stop()
        self.tool.runs.release(1, *HOLLIS)
        number = self.tool.requests.enter("service", client_id=CLIENT, asker="Daniel Oduya", words="everything", everything=True, identity_passed=True)
        for name in ("service", "teamleader", "payments"):
            page = self.pages(f"/requests/{number}", name=name)[0]
            self.assertIn("The figures are worked out when the request goes on.", page)
            self.assertNotIn("December 2026", page)
            self.assertNotIn("For the client", page)
        self.assertIn("The figures are worked out when the request goes on.", self.pages("/requests/W014", name="service")[0])


class WordForTheClientTest(PaymentTest):
    """Section 7: Received, Being checked, Approved, Paid, Came back or Ended."""
    def word(self, number):
        return self.requests.client_sees(number)

    def stop(self, client_id, on):
        self.tool.stops.set(client_id, "mlro", payments=on, charges=False)

    def both(self, number):
        """The word, after a look that it is the same with a stop."""
        client_id, word = self.requests.one(number)["client_id"], self.word(number)
        self.stop(client_id, True)
        self.assertEqual(self.word(number), word)
        self.stop(client_id, False)
        return word

    def test_x47_the_whole_way_of_a_request_with_and_without_a_stop(self):
        number = self.enter(PR02)
        seen = [self.both(number)]
        payment = self.approvals.approve(number, *LEADER)
        seen.append(self.both(number))
        self.payments.sent(payment, "payments")
        seen.append(self.both(number))
        self.payments.came_back(payment, "payments")
        seen.append(self.both(number))
        self.payments.give_up(number, "teamleader")
        seen.append(self.both(number))
        self.assertEqual(seen, ["Being checked", "Approved", "Paid", CAME_BACK, "Ended"])

    def test_the_other_stages(self):
        self.assertEqual(self.both(self.enter(PR02, amount=None)), "Received")
        self.assertEqual(self.both(self.enter(PR05, identity_passed=False)), "Being checked")
        second = self.enter(PR04)
        self.approvals.approve(second, *LEADER)
        self.assertEqual(self.both(second), "Being checked")
        self.assertEqual(self.word("W014"), "Being checked")
        self.assertEqual(set(CLIENT_SEES.values()) | {CAME_BACK, "Approved"}, {"Received", "Being checked", "Approved", "Paid", "Came back", "Ended"})

    def test_the_next_try_after_a_payment_came_back(self):
        number, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        self.payments.came_back(payment, "payments")
        self.requests.set_new_bank_account(number, "service", "Priya Nambiar", "ZZ-00-07", "20481516")
        self.assertEqual(self.both(number), CAME_BACK)
        self.requests.call_back(number, "service", "1516")
        self.approvals.approve(number, *LEADER)
        self.assertEqual(self.both(number), "Approved")

    def test_cli_03_a_new_way_needs_only_an_entry_in_both_lists(self):
        with patch.dict(HOW, portal="Client portal"), patch.dict(HOW_WORDS, portal="Client portal"), patch.dict(CONFIRMED, {"portal": "confirmed_by_portal"}), \
                patch.dict(TEXTS, confirmed_by_portal={"words": [{"from": None, "text": "Signed in to the portal with a code."}], "uses": []}):
            number = self.requests.enter("portal", client_id="FW2001", asker="Priya Nambiar", words="2500", amount=pounds(2500), how="portal")
            self.requests.confirm_identity(number, "portal", "portal")
            request = self.requests.one(number)
            check = self.requests.checks(request)[1]
            self.assertEqual((request["how"], check.state, check.reason), ("portal", "Passed", "Signed in to the portal with a code."))
            self.assertEqual(self.requests.stage(request), "Ready to approve")

    def test_n12_the_number_comes_before_the_checks(self):
        """The checks run when a request arrives (section 7, step 2), but only after it is saved with its number. When they cannot run, the number is given all the same."""
        started = []

        def run(tool, request, now, ready, ignore):
            started.append(request["number"])
            self.assertEqual(self.requests.one(request["number"])["number"], request["number"])
            raise RulesMissing("days_isa", now)
        with patch.object(ten_checks, "run", side_effect=run):
            fine, wrong = self.enter(PR02), self.enter(PR05, identity_passed=False, amount=pounds(9_000_000))
        self.assertRegex(fine, r"^W\d{3}$")
        self.assertRegex(wrong, r"^W\d{3}$")
        self.assertEqual([self.requests.one(number)["number"] for number in (fine, wrong)], [fine, wrong])
        self.assertEqual({fine, wrong}, set(started))
        self.assertIn("They could not run:", self.tool.record.entries(what="The 10 checks", about=fine)[0]["details"])


if __name__ == "__main__":
    unittest.main()
