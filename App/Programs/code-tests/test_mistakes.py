"""the tool finds our own mistakes, and a person puts them right."""
import re
import unittest

from helpers import AppTest, pounds, words
from test_payments import HEAD, HOLLIS, LEADER, PR02, PR05, PR11, PaymentTest

from app.access import HEAD_OF_COMPLIANCE
from app.mistakes import NO_MISTAKE, PUT_RIGHT, WAITS_APPROVAL, WAITS_SERVICE
from app.payments import MISSING_PART
from app.ten_checks import SERVICE

COMPLIANCE = ("headcompliance", HEAD_OF_COMPLIANCE)
ACCOUNT = "AC2005-1"


class MistakeTest(PaymentTest):
    def setUp(self):
        super().setUp()
        self.mistakes = self.tool.mistakes

    def found(self):
        return {(row["rule"], row["client_id"]): row["pounds"] for row in self.mistakes.all()}

    def of(self, client_id):
        return next(row["number"] for row in self.mistakes.all() if row["client_id"] == client_id)

    def charge(self, account, amount, day="2026-12-20", kind="Paper statements"):
        """A one-off charge that was taken."""
        with self.tool.database.change() as db:
            db.execute("INSERT INTO other_charges (kind, account, pounds, asked, noted_by, noted_on, state, decided_on) VALUES (?, ?, ?, 'By phone', 'service', ?, 'Taken', ?)",
                       [kind, account, int(pounds(amount) * 100), day, day])

    def twice(self, account, amount, kind="Paper statements", days=("2026-12-20", "2026-12-21")):
        """The same charge twice, so that rule E1 finds the second one. Gives the number of the mistake."""
        for day in days:
            self.charge(account, amount, day, kind)
        self.mistakes.look()
        return self.mistakes.all()[-1]["number"]


class FindingTest(MistakeTest):
    def test_x21_exactly_these(self):
        self.assertEqual(self.found(), {("E1", "FW2005"): pounds(150), ("E2", "FW1001"): pounds(25), ("E3", "FW1018"): pounds(3100)})
        self.assertEqual([(row["client_id"], days) for row, days in self.mistakes.late()], [("FW2003", 7)])
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE support_notes SET confirmed = 1")
        self.move(2027, 1, 5, 9)
        self.assertEqual(self.found()["E4", "FW2002"], pounds(10))
        self.assertEqual(len(self.found()), 4)

    def test_a_mistake_is_found_once(self):
        self.mistakes.look()
        self.move(2027, 1, 6, 9)
        self.assertEqual(len(self.mistakes.all()), 3)

    def test_fix02_the_two_charges_side_by_side(self):
        evidence = self.mistakes.one(self.of("FW2005"))["evidence"]
        self.assertEqual(evidence["columns"], ["", "Charge C001", "Charge C002"])
        self.assertIn(["Taken on", "5 October 2026", "6 October 2026"], evidence["rows"])

    def test_not_more_than_30_days(self):
        for day in ("2026-10-01", "2026-10-31", "2026-12-01"):
            self.charge("AC1002-1", 10, day)
        self.mistakes.look()
        self.assertEqual([row["key"] for row in self.mistakes.all() if row["client_id"] == "FW1002"], ["E1 One-off charge 2"])

    def test_two_same_day_payments_are_two_services(self):
        with self.tool.database.change() as db:
            for request in ("W090", "W091"):
                db.execute("INSERT INTO other_charges (kind, account, pounds, asked, request, noted_on, state, decided_on) VALUES ('Same-day payment', 'AC1002-1', 2500, ?, ?, '2027-01-04', 'Taken', '2027-01-04')", [request, request])
        self.mistakes.look()
        self.assertEqual(len(self.mistakes.all()), 3)

    def test_a_stopped_client_is_left_out_of_the_late_ones(self):
        self.tool.stops.set("FW2003", "mlro", payments=True, charges=False)
        self.assertEqual(self.mistakes.late(), [])

    def test_the_one_place_is_asked(self):
        self.tool.jobs.may_work = lambda job: job != "ADM-3"
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE support_notes SET confirmed = 1")
        self.move(2027, 1, 5, 9)
        self.assertEqual(len(self.mistakes.all()), 3)
        del self.tool.jobs.may_work
        self.tool.run()
        self.assertEqual(len(self.mistakes.all()), 4)


class CorrectionTest(MistakeTest):
    def test_a_charge_goes_back_into_the_account(self):
        number, before = self.of("FW2005"), self.worth(ACCOUNT)
        self.refused("Customer Services looks at it first", self.mistakes.approve, number, *LEADER)
        self.mistakes.say_yes(number, "service")
        self.assertEqual(self.mistakes.one(number)["state"], WAITS_APPROVAL)
        self.mistakes.approve(number, *LEADER)
        self.assertEqual(self.mistakes.one(number)["state"], PUT_RIGHT)
        self.assertAlmostEqual(self.worth(ACCOUNT), before + 150, delta=pounds("0.01"))
        self.assertEqual((self.in_pot("cash", ACCOUNT), self.in_pot("charges", ACCOUNT)), (0, pounds(-150)))
        self.refused("This was already done.", self.mistakes.approve, number, *LEADER)
        self.refused("This was already done.", self.mistakes.say_yes, number, "service")
        self.book_is_right()

    def test_x22_who_approves(self):
        for no, (account, amount, who) in enumerate((("AC1002-1", "250.00", "team leader"), ("AC1003-1", "250.01", "service"), ("AC1004-1", "2500.00", "service"), ("AC1006-1", "2500.01", "both"))):
            with self.subTest(amount):
                number = self.twice(account, amount, days=("2026-12-20", f"2026-12-{21 + no}"))
                self.mistakes.say_yes(number, "service")
                if who == "team leader":
                    self.refused("Customer Services team leader", self.mistakes.approve, number, *HEAD)
                    self.mistakes.approve(number, *LEADER)
                else:
                    self.refused("Head of Customer Services", self.mistakes.approve, number, *LEADER)
                    self.mistakes.approve(number, *HEAD)
                if who == "both":
                    self.assertEqual(self.mistakes.one(number)["state"], WAITS_APPROVAL)
                    self.refused("Head of Compliance", self.mistakes.approve, number, *HEAD)
                    self.mistakes.approve(number, *COMPLIANCE)
                self.assertEqual(self.mistakes.one(number)["state"], PUT_RIGHT)

    def test_one_mistake_for_several_clients_counts_as_a_total(self):
        first, second = self.twice("AC1002-1", "200"), self.twice("AC1003-1", "200")
        self.assertEqual(self.mistakes.total(self.mistakes.one(first)), pounds(400))
        self.mistakes.say_yes(first, "service")
        self.refused("Head of Customer Services", self.mistakes.approve, first, *LEADER)
        self.mistakes.say_no(second, "service")
        self.mistakes.approve(first, *LEADER)

    def test_never_the_person_who_said_yes(self):
        number = self.of("FW2005")
        self.mistakes.say_yes(number, "teamleader")
        self.refused("another person", self.mistakes.approve, number, *LEADER)
        self.mistakes.approve(number, *HEAD, stands_in=True)
        self.assertEqual(self.mistakes.one(number)["state"], PUT_RIGHT)

    def test_x23_an_open_complaint(self):
        number = self.of("FW2005")
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE clients SET open_complaint = 1 WHERE client_id = 'FW2005'")
        self.refused("There is an open complaint. The complaint handler decides.", self.mistakes.say_yes, number, "service")
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE clients SET open_complaint = 0")
        self.mistakes.say_yes(number, "service")
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE clients SET open_complaint = 1 WHERE client_id = 'FW2005'")
        self.refused("There is an open complaint.", self.mistakes.approve, number, *LEADER)

    def test_no_and_refuse(self):
        number = self.of("FW2005")
        self.mistakes.say_yes(number, "service")
        self.refused("extension 4310", self.mistakes.refuse, number, *LEADER, "Looks like money laundering")
        self.mistakes.refuse(number, *LEADER, "Ask the client first")
        self.assertEqual((self.mistakes.one(number)["state"], self.mistakes.one(number)["sent_back"]), (WAITS_SERVICE, "Ask the client first"))
        self.mistakes.say_no(number, "service")
        self.assertEqual(self.mistakes.one(number)["state"], NO_MISTAKE)
        self.assertEqual([line["lines"]["What the person decided"] for line in self.tool.jobs.lines()], ["Taken", "Not used"])
        self.mistakes.look()
        self.assertEqual(len(self.mistakes.all()), 3)
        self.assertEqual(self.in_pot("charges", ACCOUNT), 0)

    def test_the_missing_part_of_a_withdrawal(self):
        """12,000 pounds were asked for and 8,900 were paid. The 3,100 pounds already wait in "Money going out"."""
        number, worth = self.of("FW1018"), self.worth("AC1018-1")
        self.mistakes.say_yes(number, "service")
        request = self.mistakes.one(number)["request"]
        self.assertEqual((request, self.stage(request)), ("W022", "Ready to approve"))
        payment = self.approvals.approve(request, *LEADER)
        row = self.payments.one(payment)
        self.assertEqual((row["kind"], row["before_tax"], row["tax"], row["for_client"]), (MISSING_PART, pounds(3100), 0, pounds(3100)))
        self.assertEqual(self.tool.checks.run(self.now)["results"][3]["found"], [])
        self.payments.cancel(payment, "teamleader", "Wrong day")
        self.assertEqual(self.in_pot("going_out", "AC1018-1"), pounds(3100))
        self.requests.ask_again(request, "service")
        self.payments.sent(self.approvals.approve(request, *LEADER), "payments")
        self.assertEqual((self.in_pot("going_out", "AC1018-1"), self.worth("AC1018-1"), self.mistakes.one(number)["state"]), (0, worth, PUT_RIGHT))
        self.assertTrue(all(result["passed"] for result in self.tool.checks.run(self.now)["results"]))

    def test_x46_the_whole_withdrawal_decides_how_many_approve(self):
        """26,000 pounds were asked for and 22,900 were paid. The missing 3,100 pounds need two people."""
        with self.tool.database.change() as db:
            db.execute("UPDATE old_withdrawals SET asked = 2600000, paid = 2290000, date_asked = '2026-12-02' WHERE client_id = 'FW1018' AND number = 'W011'")
        self.mistakes.say_yes(self.of("FW1018"), "service")
        self.assertEqual(self.requests.one("W022")["whole_amount"], pounds(26000))
        self.assertIsNone(self.approvals.approve("W022", *LEADER))
        self.assertEqual(self.stage("W022"), "Waiting for the second approval")
        self.assertTrue(self.approvals.approve("W022", *HOLLIS))

    def test_x46_another_bank_account_needs_the_agreement_of_the_joint_client(self):
        self.mistakes.say_yes(self.of("FW1018"), "service")
        self.requests.set_new_bank_account("W022", "service", "Tom Fairclough", "ZZ-00-07", "20481516")
        self.requests.call_back("W022", "service", "1516")
        self.assertEqual(self.stage("W022"), SERVICE)
        other, = self.requests.still_to_agree(self.requests.one("W022"), self.tool.crm.client("FW1018"), self.tool.crm.people("FW1018"))
        self.requests.agree("W022", "service", other)
        self.assertEqual(self.stage("W022"), "Ready to approve")

    def test_n17_customer_services_confirmed_it(self):
        number = self.of("FW2005")
        self.assertFalse(self.mistakes.one(number)["confirmed"])
        self.mistakes.say_yes(number, "service")
        self.assertTrue(self.mistakes.one(number)["confirmed"])
        self.mistakes.refuse(number, *LEADER, "Look again")
        self.assertFalse(self.mistakes.one(number)["confirmed"])
        self.mistakes.say_no(number, "service")
        self.assertFalse(self.mistakes.one(number)["confirmed"])

    def test_who_said_yes_cannot_approve_the_missing_part(self):
        self.mistakes.say_yes(self.of("FW1018"), "teamleader")
        self.refused("another person", self.approvals.approve, "W022", *LEADER)

    def test_nothing_is_approved_while_the_book_is_wrong(self):
        number = self.of("FW2005")
        self.mistakes.say_yes(number, "service")
        with self.tool.database.change() as db:
            db.execute("DROP TRIGGER no_change")
            db.execute("UPDATE lines SET pounds = pounds + 1 WHERE row = 5")
        self.tool.checks.run(self.now)
        self.refused("The money book does not add up", self.mistakes.approve, number, *LEADER)


class WrongLineTest(MistakeTest):
    """BOK-04: the old line stays, and a new movement refers to it."""
    def setUp(self):
        super().setUp()
        self.approved(PR05)
        self.movement = next(line["movement"] for line in self.book.lines(account="AC1009-1") if line["pot"] == "tax")

    def test_a_wrong_pot(self):
        lines = self.book.lines()
        row = self.mistakes.prepare_line(self.movement, "tax", "charges", pounds(100), *HOLLIS)
        self.assertEqual(self.book.lines(), lines)
        self.refused("Only the Head of Compliance", self.mistakes.approve_line, row, *HOLLIS)
        self.mistakes.approve_line(row, *COMPLIANCE)
        self.refused("already done", self.mistakes.approve_line, row, *COMPLIANCE)
        self.assertEqual(self.book.lines()[:len(lines)], lines)
        self.assertEqual({(line["cause"], line["pot"], line["pounds"]) for line in self.book.lines()[len(lines):]},
                         {(f"Correction of movement {self.movement}", "tax", pounds(-100)), (f"Correction of movement {self.movement}", "charges", pounds(100))})
        self.book_is_right()

    def test_the_head_of_compliance_refuses(self):
        lines, row = self.book.lines(), self.mistakes.prepare_line(self.movement, "tax", "charges", pounds(100), *HOLLIS)
        self.refused("Write why", self.mistakes.refuse_line, row, *COMPLIANCE, " ")
        self.refused("Only the Head of Compliance", self.mistakes.refuse_line, row, *HOLLIS, "No")
        self.mistakes.refuse_line(row, *COMPLIANCE, "The tax is right")
        self.refused("already done", self.mistakes.approve_line, row, *COMPLIANCE)
        self.assertEqual((self.book.lines(), self.mistakes.lines()[0]["why"]), (lines, "The tax is right"))

    def test_two_prepared_corrections_cannot_move_more_than_the_line_holds(self):
        tax = next(line["pounds"] for line in self.book.lines(movement=self.movement) if line["pot"] == "tax")
        one, two = (self.mistakes.prepare_line(self.movement, "tax", "charges", tax, *HOLLIS) for _ in range(2))
        self.mistakes.approve_line(one, *COMPLIANCE)
        self.refused("does not hold", self.mistakes.approve_line, two, *COMPLIANCE)

    def test_never_the_money_of_a_client(self):
        for one, other in (("tax", "cash"), ("cash", "charges"), ("going_out", "charges")):
            self.refused("the client's money", self.mistakes.prepare_line, self.movement, one, other, pounds(1), *HOLLIS)
        self.refused("Only the Payments Manager", self.mistakes.prepare_line, self.movement, "tax", "charges", pounds(1), *LEADER)
        self.refused("does not hold", self.mistakes.prepare_line, self.movement, "tax", "charges", pounds(5000), *HOLLIS)
        self.refused("does not hold", self.mistakes.prepare_line, 1, "tax", "charges", pounds(5), *HOLLIS)


class GivesUpTest(PaymentTest):
    """APP-12, X40: the client no longer wants the money after a payment came back."""
    def back(self, start):
        number, payment = self.approved(start)
        self.payments.sent(payment, "payments")
        self.payments.came_back(payment, "payments")
        return number

    def test_x40_without_tax_it_goes_back(self):
        before = self.worth("AC2001-1")
        number = self.back(PR02)
        self.payments.give_up(number, "teamleader")
        self.assertEqual((self.worth("AC2001-1"), self.in_pot("going_out", "AC2001-1"), self.stage(number)), (before, 0, "Ended"))
        self.assertEqual(self.requests.one(number)["ended"], "Client changed their mind")
        self.refused("This was already done.", self.payments.give_up, number, "teamleader")
        self.book_is_right()

    def test_x40_with_tax_a_person_sorts_it_out(self):
        number = self.back(PR05)
        self.refused("HMRC may already have the tax, or the account is closed. A person has to sort this out.", self.payments.give_up, number, "teamleader")
        self.assertEqual((self.in_pot("going_out", "AC1009-1"), self.stage(number)), (pounds("8047.33"), SERVICE))

    def test_a_closed_account(self):
        self.refused("A person has to sort this out.", self.payments.give_up, self.back(PR11), "teamleader")

    def test_never_sent_so_the_tax_goes_back_too(self):
        number, payment = self.approved(PR05)
        self.payments.came_back(payment, "payments")
        self.payments.give_up(number, "teamleader")
        self.assertEqual((self.in_pot("tax", "AC1009-1"), self.stage(number)), (0, "Ended"))
        self.book_is_right()

    def test_a_payment_on_the_list_is_cancelled_first(self):
        number, payment = self.approved(PR02)
        self.refused("Cancel", self.payments.give_up, number, "teamleader")


class MistakePagesTest(AppTest):
    def number(self, client_id):
        return next(row["number"] for row in self.tool.mistakes.all() if row["client_id"] == client_id)

    def test_from_the_list_to_the_book(self):
        service, leader = self.sign_in("service"), self.sign_in("teamleader")
        self.assertIn("3 possible mistakes", words(service.get("/")))
        page = words(service.get("/mistakes"))
        for text in ("Copperbeck Garden Centre Ltd", "150.00", "Harriet Colwell", "25.00", "3,100.00", "Morag Kinloch", "7 working days late"):
            self.assertIn(text, page)
        address = f"/mistakes/{self.number('FW2005')}"
        self.assertIn("Charge C001 Charge C002", words(service.get(address)))
        self.assertEqual(service.post(f"{address}/yes").status_code, 200)
        self.assertIn("waits for your approval", words(leader.get("/")))
        self.assertIn("Give back 150.00 pounds", words(leader.get("/approvals")))
        self.assertEqual(service.post(f"{address}/approve").status_code, 404)
        self.assertEqual(leader.post(f"{address}/approve").status_code, 200)
        self.assertIn("150.00 pounds", words(service.get("/accounts/AC2005-1")).split("Movements")[1])
        self.assertIn("Put right", words(service.get("/mistakes")))

    def test_who_may_see_it(self):
        for name, status in (("clientcare", 200), ("headservice", 200), ("payments", 200), ("headcompliance", 200), ("handler1", 404), ("newbusiness", 404), ("mlro", 404), ("dpo", 404)):
            browser = self.sign_in(name)
            self.assertEqual(browser.get("/mistakes").status_code, status, name)
            self.assertEqual('href="/mistakes"' in browser.get("/").text, status == 200, name)

    def test_the_head_of_service_sees_why_not(self):
        self.tool.mistakes.say_yes(self.number("FW2005"), "service")
        self.assertIn("The Customer Services team leader approves this", words(self.sign_in("headservice").get(f"/mistakes/{self.number('FW2005')}")))

    def test_payments_corrects_a_line(self):
        number = self.tool.requests.enter("service", **PR05)
        self.tool.approvals.approve(number, *LEADER)
        movement = next(line["movement"] for line in self.book.lines(account="AC1009-1") if line["pot"] == "tax")
        payments = self.sign_in("payments")
        self.assertIn("/mistakes/line", payments.get("/mistakes").text)
        self.assertNotIn("/mistakes/line", self.sign_in("service").get("/mistakes").text)
        payments.post("/mistakes/line", data={"movement": movement, "wrong": "tax", "right": "charges", "amount": "100"})
        self.assertNotIn("AC1009-1", self.book.pots("charges"))
        self.assertEqual(payments.post("/mistakes/line/1/approve").status_code, 404)
        compliance = self.sign_in("headcompliance")
        self.assertIn("a line of the money book", words(compliance.get("/")))
        self.assertIn("100.00", words(compliance.get("/mistakes")))
        compliance.post("/mistakes/line/1/approve")
        self.assertEqual(self.book.pots("charges")["AC1009-1"], pounds(100))
        self.assertIn("Approved by headcompliance", words(payments.get("/mistakes")))

    def test_the_missing_part_shows_when_the_client_asked(self):
        self.tool.mistakes.say_yes(self.number("FW1018"), "service")
        self.assertIn("Asked for on 2 November 2026.", words(self.sign_in("teamleader").get("/requests/W022")))

    def test_x40_the_button(self):
        number = self.tool.requests.enter("service", **PR02)
        payment = self.tool.approvals.approve(number, *LEADER)
        self.tool.payments.sent(payment, "payments")
        self.tool.payments.came_back(payment, "payments")
        self.assertNotIn("no longer wants the money", words(self.sign_in("service").get(f"/requests/{number}")))
        leader = self.sign_in("teamleader")
        address = re.search(r'action="([^"]*give-up)"', leader.get(f"/requests/{number}").text)[1]
        self.assertEqual(self.sign_in("service").post(address).status_code, 404)
        leader.post(address)
        self.assertIn("Ended", words(leader.get(f"/requests/{number}")))


if __name__ == "__main__":
    unittest.main()
