"""a request is approved, booked and paid."""
import re
import shutil
import unittest
import zipfile
from dataclasses import replace
from datetime import date, datetime, timedelta

from helpers import FIRST_DAY, ToolTest, pounds

from app.access import HEAD_OF_SERVICE, PAYMENTS_MANAGER, TEAM_LEADER
from app.bank import NotPossible
from app.book import Line
from app.library import SHARED
from app.ten_checks import HOLD, READY, SERVICE

LEADER, HEAD, HOLLIS = ("teamleader", TEAM_LEADER), ("headservice", HEAD_OF_SERVICE), ("payments", PAYMENTS_MANAGER)
PR02 = {"client_id": "FW2001", "asker": "Priya Nambiar", "words": "2500 from the ISA", "amount": pounds(2500), "identity_passed": True}
PR03 = {"client_id": "FW1004", "asker": "Owen Prytherch", "words": "25,000", "amount": pounds(25000), "identity_passed": True}
PR04 = {"client_id": "FW1022", "asker": "Marcus Tidewell", "words": "25,000.01", "amount": pounds("25000.01"), "identity_passed": True}
PR05 = {"client_id": "FW1009", "asker": "Alastair Penhallow", "words": "10k", "amount": pounds(10000), "identity_passed": True, "wise": True, "tax_told": True, "other_pension": "No"}
PR11 = {"client_id": "FW1005", "asker": "Jessica Marlowe", "words": "everything", "everything": True, "identity_passed": True}
PR12 = {"client_id": "FW1013", "asker": "Peter Wanjala", "words": "5000 to my new account", "amount": pounds(5000), "identity_passed": True, "new_bank_account": ("Peter Wanjala", "ZZ-00-07", "30481234")}
PR15 = {"client_id": "FW1021", "asker": "Simon Brackenfold", "words": "4000 today", "amount": pounds(4000), "same_day": True, "identity_passed": True}


class PaymentTest(ToolTest):
    def setUp(self):
        super().setUp()
        self.now = FIRST_DAY
        self.start()

    def start(self, **parts):
        self.open(clock=lambda: self.now, **parts)
        self.requests, self.approvals, self.payments = self.tool.requests, self.tool.approvals, self.tool.payments

    def move(self, *when):
        self.now = datetime(*when)
        self.tool.run()

    def enter(self, start, who="service", **more):
        return self.requests.enter(who, **(start | more))

    def approved(self, start, **more):
        """A request that the team leader approved, and the payment that came out of it."""
        number = self.enter(start, **more)
        return number, self.approvals.approve(number, *LEADER)

    def stage(self, number):
        return self.requests.stage(self.requests.one(number))

    def worth(self, account):
        return self.tool.value(account, self.now.date()).result

    def on_list(self):
        return {row["number"]: row["state"] for row in self.payments.ready_for_payments()}

    def in_pot(self, pot, account):
        return self.book.pots(pot).get(account, pounds(0))

    def refused(self, words, work, /, *values, **more):
        with self.assertRaisesRegex(NotPossible, re.escape(words)):
            work(*values, **more)

    def book_is_right(self, **found):
        """The daily check finds only the 3,100 pounds of FW1018, as on the first day."""
        check = self.tool.checks.run(self.now)
        self.assertTrue(check["money_may_move"])
        self.assertEqual([words[:8] for result in check["results"] for words in result["found"]], ["AC1018-1"])


class ApprovalTest(PaymentTest):
    def test_app01_the_limit_of_25000_pounds(self):
        first, second = self.enter(PR03), self.enter(PR04)
        self.assertEqual(self.approvals.approve(first, *LEADER), "P-0001")
        self.assertIsNone(self.approvals.approve(second, *LEADER))
        self.assertEqual((self.stage(first), self.stage(second)), ("With Payments", "Waiting for the second approval"))
        self.assertEqual(self.approvals.approve(second, *HOLLIS), "P-0002")
        self.assertEqual(self.stage(second), "With Payments")
        self.book_is_right()

    def test_x10_who_worked_on_it_cannot_approve(self):
        number = self.enter(PR02, identity_passed=False)
        self.requests.confirm_identity(number, "teamleader")
        self.refused("You entered or confirmed this request, so another person must approve it.", self.approvals.approve, number, *LEADER)
        self.assertEqual(self.approvals.approve(number, *HEAD, stands_in=True), "P-0001")

    def test_who_agreed_or_called_back_or_set_the_amount_counts_too(self):
        for no, step in enumerate((lambda n: self.requests.set_amount(n, "teamleader", pounds(10)), lambda n: self.requests.call_back(n, "teamleader", "1234", team_leader=True))):
            number = self.enter(PR12, amount=pounds(20 + no))
            step(number)
            if no == 0:
                self.requests.call_back(number, "service", "1234")
            self.refused("You entered or confirmed this request", self.approvals.approve, number, *LEADER)

    def test_the_head_of_service_only_stands_in(self):
        number = self.enter(PR02)
        self.refused("team leader gives the first approval", self.approvals.approve, number, *HEAD)
        self.assertEqual(self.approvals.approve(number, *HEAD, stands_in=True), "P-0001")

    def test_x11_payments_cannot_give_both_approvals(self):
        number = self.enter(PR04)
        self.refused("team leader gives the first approval", self.approvals.approve, number, *HOLLIS)
        self.approvals.approve(number, *LEADER)
        self.refused("The Payments Manager gives the second approval.", self.approvals.approve, number, *LEADER)
        self.refused("The Payments Manager gives the second approval.", self.approvals.approve, number, *HEAD, stands_in=True)
        self.assertEqual(self.on_list(), {})
        self.assertEqual([(row["who"], row["about"]) for row in self.tool.record.entries(what="Approval not possible")], [("payments", number), ("teamleader", number), ("headservice", number)])

    def test_nobody_else_can_approve(self):
        number = self.enter(PR02)
        for who, job in (("service", "Customer Services adviser"), ("headcompliance", "Head of Compliance"), ("mlro", "Money Laundering Reporting Officer (MLRO)")):
            self.refused("team leader gives the first approval", self.approvals.approve, number, who, job)

    def test_x12_the_request_of_december_waits_for_the_second_approval(self):
        self.assertEqual(self.stage("W020"), "Waiting for the second approval")
        given = self.approvals.valid(self.requests.one("W020"))
        self.assertEqual([(row["who"], row["at"]) for row in given], [("teamleader", "2026-12-15")])
        self.assertEqual(self.approvals.approve("W020", *HOLLIS), "P-0001")
        self.assertEqual([approval["who"] for approval in self.payments.one("P-0001")["approvals"]], ["teamleader", "payments"])

    def test_app04_a_change_after_the_first_approval_needs_both_again(self):
        steps = (lambda n: self.requests.set_amount(n, "service", pounds(30000)), lambda n: self.requests.set_new_bank_account(n, "service", "Tidewell Marine Supplies Ltd", "ZZ-00-07", "30481234"))
        for step in steps:
            number = self.enter(PR04, amount=pounds("25000.01") + len(self.requests.all()))
            self.approvals.approve(number, *LEADER)
            step(number)
            self.assertEqual(self.approvals.valid(self.requests.one(number)), [])
            self.assertNotEqual(self.stage(number), "Waiting for the second approval")
        self.requests.set_amount("W022", "service", pounds("25002.01"))  # back to the old amount: the approval does not come back
        self.assertEqual(self.stage("W022"), READY)

    def test_the_approver_approves_what_was_on_the_page(self):
        number = self.enter(PR02)
        seen = self.approvals.seen(self.requests.one(number))
        self.requests.set_amount(number, "service", pounds(26))
        self.refused("The request was changed while you were looking at it", self.approvals.approve, number, *LEADER, seen=seen)

    def test_x7_the_value_fell_below_the_amount(self):
        number = self.enter(PR02, amount=pounds(31300))
        self.move(2027, 1, 5, 10)
        with self.tool.database.change() as db:
            db.execute("UPDATE prices SET price = price / 2 WHERE day = '2027-01-05'")
        self.refused("The amount is more than the account is worth today", self.approvals.approve, number, *LEADER)
        self.assertEqual(self.on_list(), {})

    def test_a_refused_approval_goes_back_to_customer_services(self):
        number = self.enter(PR02)
        self.refused("Write why", self.approvals.refuse, number, *LEADER, "")
        self.approvals.refuse(number, *LEADER, "Ask Priya again if it is 2,500 or 25,000.")
        self.assertEqual((self.stage(number), self.requests.one(number)["sent_back"]), (SERVICE, "Ask Priya again if it is 2,500 or 25,000."))
        self.refused("Ask Priya again", self.approvals.approve, number, *LEADER)
        self.requests.ask_again(number, "service")
        self.assertEqual(self.stage(number), READY)
        self.refused("team leader gives the first approval", self.approvals.refuse, number, *HOLLIS, "No")

    def test_app11_when_the_page_was_opened_and_when_it_was_decided(self):
        number = self.enter(PR02)
        self.approvals.opened(number, "teamleader")
        self.now += timedelta(seconds=40)
        self.approvals.refuse(number, *LEADER, "Ask again")
        self.requests.ask_again(number, "service")
        self.approvals.opened(number, "teamleader")
        self.now += timedelta(seconds=30)
        self.approvals.approve(number, *LEADER)
        self.assertEqual([(row["decision"], row["opened_at"], row["at"]) for row in self.approvals.decisions(number)],
                         [("Refused", "2027-01-04 10:00:00", "2027-01-04 10:00:40"), ("Approved", "2027-01-04 10:00:40", "2027-01-04 10:01:10")])
        self.assertIn("page opened 2027-01-04 10:00:40", self.tool.record.entries(what="Approved")[0]["details"])

    def test_app08_who_waits_longer_than_a_working_day(self):
        number = self.enter(PR04)
        self.approvals.approve(number, *LEADER)
        self.assertEqual([row["number"] for row in self.approvals.waiting_too_long()], ["W020"])
        self.move(2027, 1, 5, 10)
        self.assertEqual(len(self.approvals.waiting_too_long()), 1)
        self.move(2027, 1, 6, 10)
        self.assertEqual([row["number"] for row in self.approvals.waiting_too_long()], ["W020", number])

    def test_a_stop_a_wrong_book_and_a_price_stop_the_approval(self):
        number = self.enter(PR02)
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        self.refused("On hold. Reason not shown.", self.approvals.approve, number, *LEADER)
        self.tool.stops.set("FW2001", "mlro", payments=False, charges=False)
        option = self.book.account("AC2001-1")["option"]
        with self.tool.database.change() as db:
            db.execute("UPDATE prices SET used = 0 WHERE option = ? AND day = '2027-01-04'", [option])
        self.refused(f"The price for {option} is not right today.", self.approvals.approve, number, *LEADER)
        self.tool.prices.settle(option, date(2027, 1, 4), "payments")
        with self.tool.database.change() as db:
            db.execute("DROP TRIGGER no_change")
            db.execute("UPDATE lines SET pounds = pounds + 1 WHERE row = 5")
        self.tool.checks.run(self.now)
        self.refused("The money book does not add up. All approvals have stopped.", self.approvals.approve, number, *LEADER)

    def test_same_day_needs_the_last_approval_before_13(self):
        number = self.enter(PR15)
        self.now = datetime(2027, 1, 4, 13)
        self.refused("It is after 13:00", self.approvals.approve, number, *LEADER)
        self.now = datetime(2027, 1, 4, 12, 59)
        self.assertEqual(self.approvals.approve(number, *LEADER), "P-0001")
        self.now = datetime(2027, 1, 4, 14)
        self.assertEqual(self.on_list(), {"P-0001": "Ready"})
        self.move(2027, 1, 5, 9)
        self.assertEqual((self.on_list(), self.stage(number)), ({"P-0001": "Ready"}, "With Payments"))


class BookingTest(PaymentTest):
    def test_app05_everything_is_booked_together(self):
        before, (_, payment) = self.worth("AC2001-1"), self.approved(PR02)
        self.assertEqual(self.worth("AC2001-1"), before - 2500)
        self.assertEqual((self.in_pot("going_out", "AC2001-1"), payment), (pounds(2500), "P-0001"))
        self.book_is_right()

    def test_app07_the_fields_of_the_list(self):
        first, second = self.enter(PR04), self.enter(PR05)
        for number, person in ((first, LEADER), (second, LEADER), (first, HOLLIS)):
            self.approvals.approve(number, *person)
        pension, company = self.payments.ready_for_payments()
        self.assertEqual({name: company[name] for name in ("number", "replaces", "kind", "request", "client_id", "account", "same_day", "due", "state")},
                         {"number": "P-0002", "replaces": None, "kind": "Withdrawal", "request": first, "client_id": "FW1022", "account": "AC1022-1", "same_day": False, "due": "2027-01-11", "state": "Ready"})
        self.assertEqual([(row["who"], row["role"], row["at"]) for row in company["approvals"]], [("teamleader", TEAM_LEADER, "2027-01-04 10:00"), ("payments", PAYMENTS_MANAGER, "2027-01-04 10:00")])
        self.assertEqual((pension["kind"], pension["before_tax"], pension["tax"], pension["for_client"]), ("Withdrawal", pounds(10000), pounds("1952.67"), pounds("8047.33")))
        self.assertRegex(pension["full_number"], r"^\d{8}$")
        self.assertRegex(pension["sort_code"], r"^ZZ-")
        self.assertEqual(pension["name"], "Alastair Penhallow")
        self.assertTrue(pension["confirmed_on"] <= pension["usable_from"] <= "2027-01-04")

    def test_the_movements_of_example_1(self):
        self.approved(PR05)
        self.payments.sent("P-0001", "payments")
        lines = [line for line in self.book.lines(account="AC1009-1") if line["kind"] != "Opening value"]
        self.assertEqual([(line["pot"], line["pounds"]) for line in lines],
                         [("investments", pounds(-10000)), ("cash", pounds(10000)), ("cash", pounds(-10000)), ("going_out", pounds("8047.33")), ("tax", pounds("1952.67")),
                          ("going_out", pounds("-8047.33")), ("outside", pounds("8047.33"))])
        self.assertEqual([name for name, _ in self.book.why(lines[2]["movement"])], ["Tax"])

    def test_x4_all_or_nothing_and_only_once(self):
        number, write, calls = self.enter(PR05), self.book.write, []

        def closed_in_the_middle(*values, **more):
            calls.append(values)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return write(*values, **more)
        self.book.write = closed_in_the_middle
        lines = len(self.book.lines())
        with self.assertRaises(KeyboardInterrupt):
            self.approvals.approve(number, *LEADER)
        self.start()
        self.assertEqual((len(self.book.lines()), self.on_list(), self.stage(number)), (lines, {}, READY))
        self.approvals.approve(number, *LEADER)
        self.start()
        self.refused("This was already done.", self.approvals.approve, number, *LEADER)
        self.assertEqual((len(self.book.lines()), self.on_list()), (lines + 5, {"P-0001": "Ready"}))
        self.book_is_right()

    def test_req13_a_client_takes_everything_out(self):
        number, payment = self.approved(PR11)
        account = lambda: self.book.account("AC1005-1")
        self.assertEqual(self.payments.one(payment)["for_client"], pounds("18118.38"))
        self.assertEqual((account()["units"], account()["cash"], account()["status"]), (0, 0, "Open"))
        self.assertEqual(self.in_pot("charges", "AC1005-1"), pounds("7.62"))
        self.assertEqual(self.tool.charges.open("AC1005-1", self.now.date()), [])
        self.book_is_right()
        self.payments.sent(payment, "payments")
        self.assertEqual((account()["status"], account()["closed"]), ("Closed", "2027-01-04"))
        self.book_is_right()

    def test_pen05_after_the_first_pension_withdrawal(self):
        self.move(2027, 1, 18, 10)
        self.approved(PR05)
        self.assertIsNone(self.tool.pensions.of("AC1009-1")["first_taken_on"])
        self.payments.sent("P-0001", "payments")
        pension = self.tool.pensions.of("AC1009-1")
        self.assertEqual((pension["first_taken_on"], pension["statement_due"], pension["tax_free_taken"]), ("2027-01-18", "2027-02-17", pounds(2500)))
        self.assertEqual([row["account"] for row in self.tool.pensions.statements_to_send()], ["AC1009-1"])
        self.tool.pensions.statement_sent("AC1009-1", "service", self.now.date())
        self.assertEqual(self.tool.pensions.statements_to_send(), [])

    def test_a_second_pension_withdrawal_in_the_same_tax_month_is_seen_at_once(self):
        self.approved(PR05)
        number = self.enter(PR05, amount=pounds(300))
        self.assertIn("second withdrawal in the same tax month", str(self.requests.checks(self.requests.one(number))))

    def test_what_is_booked_or_approved_is_no_longer_there_for_others(self):
        later = self.enter(PR04, client_id="FW2003", asker="Morag Kinloch", amount=pounds(30001))  # W020 of this client already has one approval
        worth = self.worth("AC2003-1")
        self.requests.set_amount(later, "service", worth - 30000 + 1)
        self.assertEqual(self.stage(later), SERVICE)

    def test_nothing_can_be_changed_after_the_last_approval(self):
        number, _ = self.approved(PR02)
        for work in (lambda: self.requests.set_amount(number, "service", pounds(1)), lambda: self.requests.use_held_bank_account(number, "service"), lambda: self.requests.end(number, "service", "Refused")):
            self.refused("cannot be changed any more", work)


class ListTest(PaymentTest):
    def test_x8_a_new_bank_account_waits_its_3_days(self):
        number = self.enter(PR12)
        self.requests.call_back(number, "service", "1234")
        self.move(2027, 1, 5, 10)
        self.assertEqual(self.approvals.approve(number, *LEADER), "P-0001")
        self.assertEqual((self.on_list(), self.stage(number)), ({}, "With Payments"))
        self.refused("can be used from 7 January 2027", self.payments.sent, "P-0001", "payments")
        self.move(2027, 1, 7, 9)
        self.assertEqual(self.on_list(), {"P-0001": "Ready"})
        self.book_is_right()

    def test_sent_only_once(self):
        number, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        self.assertEqual((self.stage(number), self.payments.one(payment)["sent_on"]), ("Paid", "2027-01-04"))
        self.refused("This was already done.", self.payments.sent, payment, "payments")
        self.assertEqual(self.in_pot("going_out", "AC2001-1"), 0)
        self.book_is_right()

    def test_x24_a_stop_takes_the_payment_off_the_list(self):
        number, payment = self.approved(PR02)
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        self.assertEqual((self.on_list(), self.stage(number)), ({payment: "On hold"}, HOLD))
        self.refused("On hold. Reason not shown.", self.payments.sent, payment, "payments")
        self.tool.stops.set("FW2001", "senioraml", payments=False, charges=False)
        self.assertEqual((self.on_list(), self.stage(number)), ({payment: "Ready"}, "With Payments"))

    def test_the_checks_run_again_before_the_payment_is_sent(self):
        number, payment = self.approved(PR02)
        with self.tool.crm.database.change() as db:
            db.execute("INSERT INTO permissions (client_id, full_name, kind, confirmed) VALUES ('FW2001', 'Ravi Nambiar', 'Power of attorney', 0)")
        self.assertEqual((self.on_list(), self.stage(number)), ({payment: "On hold"}, SERVICE))
        self.refused("Client Care has not checked a permission", self.payments.sent, payment, "payments")

    def test_app09_and_app10_a_cancelled_payment(self):
        before = self.worth("AC2001-1")
        number, payment = self.approved(PR02)
        self.payments.cancel(payment, "teamleader", "Priya wants 2,600 pounds.")
        self.assertEqual((self.worth("AC2001-1"), self.on_list(), self.stage(number)), (before, {payment: "Cancelled"}, SERVICE))
        self.assertEqual((self.in_pot("going_out", "AC2001-1"), self.in_pot("cash", "AC2001-1")), (0, 0))
        self.requests.set_amount(number, "service", pounds(2600))
        self.requests.ask_again(number, "service")
        self.assertEqual(self.stage(number), READY)
        self.assertEqual(self.approvals.approve(number, *LEADER), "P-0002")
        self.assertEqual(self.on_list(), {"P-0001": "Cancelled", "P-0002": "Ready"})
        self.assertEqual((self.payments.one("P-0002")["replaces"], self.payments.one("P-0001")["before_tax"]), ("P-0001", pounds(2500)))
        self.book_is_right()

    def test_a_sent_payment_cannot_be_cancelled(self):
        _, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        self.refused("was sent", self.payments.cancel, payment, "teamleader", "Too late")

    def test_cancelled_after_everything_was_taken_out(self):
        """The charge for December stays taken. The part of January goes back, because the account goes on."""
        number, payment = self.approved(PR11)
        self.payments.cancel(payment, "teamleader", "Changed mind")
        self.assertEqual(self.worth("AC1005-1"), pounds("18126.00") - pounds("6.75"))
        self.assertEqual(self.in_pot("charges", "AC1005-1"), pounds("6.75"))
        self.assertEqual([row["month"] for row in self.tool.database.rows("SELECT month FROM monthly_charges WHERE account = 'AC1005-1'")], ["2026-12"])
        self.requests.end(number, "service", "Client changed their mind")
        self.assertEqual(self.stage(number), "Ended")
        self.book_is_right()

    def test_a_pension_withdrawal_that_was_cancelled_leaves_no_tax_behind(self):
        number, payment = self.approved(PR05)
        self.payments.cancel(payment, "teamleader", "Changed mind")
        self.assertEqual(self.in_pot("tax", "AC1009-1"), 0)
        self.requests.ask_again(number, "service")
        self.assertEqual(self.stage(number), READY)
        self.approvals.approve(number, *LEADER)
        self.assertEqual(self.payments.one("P-0002")["tax"], pounds("1952.67"))

    def test_x3_a_payment_that_comes_back(self):
        number, payment = self.approved(PR05)
        self.book_is_right()
        self.payments.sent(payment, "payments")
        self.book_is_right()
        self.payments.came_back(payment, "payments")
        self.book_is_right()
        self.assertEqual(self.in_pot("going_out", "AC1009-1"), pounds("8047.33"))
        bank = self.requests.bank_of(self.requests.one(number))
        self.assertEqual((bank["state"], self.stage(number)), ("Not used any more", SERVICE))
        self.refused("This was already done.", self.payments.came_back, payment, "payments")
        self.refused("amount stays the same", self.requests.set_amount, number, "service", pounds(5))
        self.refused("already taken out of the account", self.requests.end, number, "service", "Refused")

        self.requests.set_new_bank_account(number, "service", "Alastair Penhallow", "ZZ-00-07", "30481234")
        self.requests.call_back(number, "service", "1234")
        self.assertEqual(self.stage(number), READY)
        units, tax = self.book.account("AC1009-1")["units"], self.in_pot("tax", "AC1009-1")
        self.assertEqual(self.approvals.approve(number, *LEADER), "P-0002")
        self.assertEqual((self.book.account("AC1009-1")["units"], self.in_pot("tax", "AC1009-1")), (units, tax))
        self.move(2027, 1, 7, 10)
        self.assertEqual(self.on_list(), {"P-0001": "Came back", "P-0002": "Ready"})
        second = self.payments.one("P-0002")
        self.assertEqual((second["replaces"], second["before_tax"], second["tax"], second["for_client"]), ("P-0001", pounds(10000), pounds(0), pounds("8047.33")))
        self.book_is_right()
        self.payments.sent("P-0002", "payments")
        self.assertEqual(self.stage(number), "Paid")
        self.assertEqual(self.tool.pensions.of("AC1009-1")["tax_free_taken"], pounds(2500))
        self.book_is_right()

    def test_a_payment_that_was_never_sent_gives_its_tax_to_the_next_number(self):
        number, payment = self.approved(PR05)
        self.payments.came_back(payment, "payments")
        self.book_is_right()
        self.requests.set_new_bank_account(number, "service", "Alastair Penhallow", "ZZ-00-07", "30481234")
        self.requests.call_back(number, "service", "1234")
        self.approvals.approve(number, *LEADER)
        self.assertEqual(self.payments.one("P-0002")["tax"], pounds("1952.67"))

    def test_a_payment_that_comes_back_after_the_account_closed(self):
        number, payment = self.approved(PR11)
        self.payments.sent(payment, "payments")
        self.payments.came_back(payment, "payments")
        self.requests.set_new_bank_account(number, "service", "Jessica Marlowe", "ZZ-00-07", "30481234")
        self.requests.call_back(number, "service", "1234")
        self.assertEqual(self.approvals.approve(number, *LEADER), "P-0002")
        self.assertEqual(self.payments.one("P-0002")["for_client"], pounds("18118.38"))
        self.payments.cancel("P-0002", "teamleader", "Wrong account again")  # the money stays with us until there is a right bank account
        self.assertEqual((self.stage(number), self.in_pot("going_out", "AC1005-1")), (SERVICE, pounds("18118.38")))
        self.book_is_right()


class EverythingTest(PaymentTest):
    """What an approval of "everything" counts for. FW1006 has 240,480 pounds in an ISA."""
    def setUp(self):
        super().setUp()
        self.number = self.enter(PR11, client_id="FW1006", asker=self.tool.crm.client("FW1006")["main_contact"])
        self.approvals.approve(self.number, *LEADER)

    def test_the_price_and_a_charge_change_nothing(self):
        self.move(2027, 1, 5, 10)
        self.tool.runs.release(self.tool.runs.waiting()[0]["row"], *HOLLIS)
        self.assertEqual(self.stage(self.number), "Waiting for the second approval")
        self.assertEqual(self.approvals.approve(self.number, *HOLLIS), "P-0001")

    def test_money_that_came_in_needs_the_first_approval_again(self):
        with self.tool.database.change() as db:
            self.book.write(db, self.now, "Money in", "Test", [Line("AC1006-1", "cash", pounds(10)), Line("AC1006-1", "outside", pounds(-10))])
        self.assertEqual(self.stage(self.number), READY)
        self.refused("team leader gives the first approval", self.approvals.approve, self.number, *HOLLIS)

    def test_a_correction_needs_the_first_approval_again(self):
        with self.tool.database.change() as db:
            self.book.write(db, self.now, "Charge given back", "Correction C-0001", [Line("AC1006-1", "charges", pounds(-10)), Line("AC1006-1", "cash", pounds(10))])
        self.assertEqual(self.stage(self.number), READY)

    def test_the_amount_can_move_above_the_limit_while_the_page_is_open(self):
        number = self.enter(PR11)
        seen = self.approvals.seen(self.requests.one(number))
        value = self.tool.value
        self.tool.value = lambda account, day: replace(value(account, day), result=pounds(26000)) if account == "AC1005-1" else value(account, day)
        self.assertIsNone(self.approvals.approve(number, *LEADER, seen=seen))
        self.assertEqual(self.stage(number), "Waiting for the second approval")
        self.tool.value = value
        self.assertEqual(self.stage(number), "Waiting for the second approval")  # also when it falls below the limit again
        self.assertEqual(self.approvals.approve(number, *HOLLIS), "P-0001")


class SuspicionTest(PaymentTest):
    """REQ-12: no word about money laundering is stored, also not in a box for a reason."""
    WORDS = ("I think this is money laundering", "He is hiding where the money comes from", "Ask the MLRO first", "This looks suspicious to me", "An AML question")

    def nothing_saved(self, work, *values):
        self.assertTrue(values)
        for words in self.WORDS:
            before = len(self.tool.record.entries())
            self.refused("extension 4310", work, *[words if value is Ellipsis else value for value in values])
            self.assertEqual(len(self.tool.record.entries()), before)

    def test_the_boxes_for_a_reason(self):
        number = self.enter(PR02)
        self.nothing_saved(self.approvals.refuse, number, *LEADER, ...)
        self.nothing_saved(self.payments.cancel, self.approvals.approve(number, *LEADER), "teamleader", ...)
        self.nothing_saved(self.tool.other_charges.paper_statements, "AC1002-1", "service", ...)
        for file in self.folder.glob("*.sqlite*"):
            self.assertNotIn(b"hiding where", file.read_bytes())

    def test_the_boxes_of_a_new_request(self):
        for box in ("words", "differs", "warning"):
            self.refused("extension 4310", self.enter, PR02, **{box: self.WORDS[0]})
        self.assertEqual(len(self.requests.all()), 2)

    def test_other_words_are_fine(self):
        number = self.enter(PR02, words="He has a new address. The money comes from the ISA", warning="A caller told her what to say")
        self.assertTrue(number)


class SwitchAndRulesTest(PaymentTest):
    def test_x32_all_money_that_leaves(self):
        _, payment = self.approved(PR02)
        self.tool.switches.stop("payments", PAYMENTS_MANAGER)
        self.assertEqual(self.on_list(), {payment: "Ready"})  # the switch stops the sending, and "On hold" would send people to the MLRO
        self.assertEqual(self.approved(PR15)[1], "P-0002")
        self.refused("All money that leaves is stopped", self.payments.sent, payment, "payments")
        self.refused("Choose the reason.", self.tool.switches.switch_on, "payments", PAYMENTS_MANAGER)
        self.tool.switches.switch_on("payments", PAYMENTS_MANAGER, "It was a test")
        self.assertTrue(self.tool.switches.money_is_stopped())
        self.refused("must agree too", self.tool.switches.switch_on, "payments", PAYMENTS_MANAGER, "It was a test")
        self.tool.switches.switch_on("headservice", HEAD_OF_SERVICE)
        self.assertEqual([(use["turned"], use["who"], use["reason"]) for use in self.tool.switches.uses()],
                         [("on", "headservice", "It was a test"), ("agreed", "payments", "It was a test"), ("off", "payments", None)])
        self.assertFalse(self.tool.switches.money_is_stopped())
        self.payments.sent(payment, "payments")
        self.refused("Only the Payments Manager or the Head of Customer Services", self.tool.switches.stop, "teamleader", TEAM_LEADER)
        self.tool.switches.stop("headservice", HEAD_OF_SERVICE)
        self.tool.switches.switch_on("headservice", HEAD_OF_SERVICE, "It was a test")
        self.assertTrue(self.tool.switches.money_is_stopped())  # a yes from last time does not count again

    def test_x37_a_document_has_a_new_version(self):
        library = self.folder / "library"
        shutil.copytree(SHARED, library)
        file = next(library.glob("11 *"))
        with zipfile.ZipFile(file) as old:
            parts = {name: old.read(name) for name in old.namelist()}
        changed = re.sub(rb"(>11</w:t>.*?<w:t[^>]*>)4(</w:t>)", rb"\g<1>5\2", parts["word/document.xml"], count=1, flags=re.S)
        self.assertNotEqual(changed, parts["word/document.xml"])
        with zipfile.ZipFile(file, "w") as new:
            for name, data in parts.items():
                new.writestr(name, changed if name == "word/document.xml" else data)
        number = self.enter(PR02)
        self.start(library=library)
        self.refused("Rules need checking: document 11 is now version 5. Nothing is approved or charged until then.", self.approvals.approve, number, *LEADER)
        next(library.glob("07 *")).unlink()
        self.start(library=library)
        self.assertIn("document 07 was not found", self.tool.library.problem(FIRST_DAY))

    def test_the_library_has_the_versions_of_the_rules(self):
        self.assertIsNone(self.tool.library.problem(FIRST_DAY))

    def test_payments_checks_a_price(self):
        day = date(2027, 1, 5)
        feed = self.tool.feed
        self.start(feed=lambda one: feed(one) | ({"Growth": feed(date(2027, 1, 4))["Growth"] * 2, "Steady": None} if one == day else {}))
        self.move(2027, 1, 5, 9)
        self.assertEqual([row["option"] for row in self.tool.prices.to_check(day)], ["Growth", "Steady"])
        self.refused("Type the price", self.tool.prices.settle, "Steady", day, "payments")
        self.tool.prices.settle("Growth", day, "payments")
        self.tool.prices.settle("Steady", day, "payments", pounds("1.2001"))
        self.assertEqual((self.tool.prices.to_check(day), self.tool.prices.today("Steady", day)), ([], pounds("1.2001")))
        self.refused("already", self.tool.prices.settle, "Steady", day, "payments", pounds("1.3"))


if __name__ == "__main__":
    unittest.main()
