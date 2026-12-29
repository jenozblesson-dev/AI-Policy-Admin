"""accounts from onboarding, and money that comes in."""
import unittest
from datetime import date, datetime

from helpers import AppTest, pounds, words
from test_payments import HOLLIS, LEADER, PR02, PR03, PaymentTest

from app.access import HEAD_OF_SERVICE, PAYMENTS_MANAGER
from app.money_in import BOOKED, SENT_BACK, WAITS
from app.other_charges import OPENING

NEW_YEAR = date(2027, 1, 4)
COMPANY = "AC3001-1"


class MoneyTest(PaymentTest):
    def arrived(self, account, amount, sender, *who, day=NEW_YEAR, **more):
        row = self.tool.money_in.enter(account, day, pounds(amount), sender, *(who or HOLLIS), **more)
        return self.tool.money_in.one(row)

    def open_company(self):
        self.tool.onboarding.open_practice_company(self.tool.crm, self.now.date())
        self.tool.run()


class NewAccountTest(MoneyTest):
    def test_inc01_a_line_of_onboarding_makes_an_account(self):
        self.assertIsNone(self.book.account(COMPANY))
        self.open_company()
        account = self.book.account(COMPANY)
        self.assertEqual((account["client_id"], account["product"], account["option"], account["status"], account["opened"]),
                         ("FW3001", "Investment Account", "Steady", "Waiting for the first money", "2027-01-04"))
        self.assertEqual(self.worth(COMPANY), 0)

    def test_each_line_makes_one_account_only(self):
        self.open_company()
        self.tool.run()
        self.start()
        self.tool.run()
        self.assertEqual(len(self.book.accounts()), 40)
        self.assertEqual([row["about"] for row in self.tool.record.entries(what="Account made")], [COMPANY])

    def test_a_line_waits_until_the_crm_knows_the_client(self):
        self.tool.onboarding.add("FW3002", "Investment Account", self.now.date(), "Growth", pounds(2000), None)
        self.tool.run()
        self.assertEqual(len(self.book.accounts()), 39)

    def test_x29_the_first_money_opens_it_and_the_charge_waits(self):
        self.open_company()
        self.assertEqual(self.tool.other_charges.waiting(), [])
        money = self.arrived(COMPANY, 5000, "Greyfold Pumps Ltd")
        self.assertEqual((money["state"], money["first"]), (BOOKED, 1))
        account = self.book.account(COMPANY)
        self.assertEqual((account["status"], account["units"], account["cash"]), ("Open", pounds("4158.3500"), 0))
        charge, = self.tool.other_charges.waiting()
        self.assertEqual((charge["account"], charge["kind"], charge["pounds"]), (COMPANY, OPENING, 150))
        self.arrived(COMPANY, 6000, "Greyfold Pumps Limited")
        self.assertEqual(len(self.tool.other_charges.waiting()), 1)
        self.tool.other_charges.release(charge["row"], *HOLLIS)
        self.assertEqual(self.in_pot("charges", COMPANY), 150)
        self.book_is_right()

    def test_the_monthly_charge_counts_from_the_first_money(self):
        self.open_company()
        self.move(2027, 1, 20, 10)
        self.arrived(COMPANY, 5000, "Greyfold Pumps Ltd", day=date(2027, 1, 20))
        self.move(2027, 2, 1, 10)
        charge = self.tool.charges.for_month(COMPANY, 2027, 1)
        self.assertIn("12 / 31 days", " ".join(step.how for step in charge.sum.steps))
        run = next(run for run in self.tool.runs.all() if run["month"] == "2027-01")
        self.assertEqual([check.no for check in self.tool.runs.checks(run) if check.problem], [])

    def test_nobody_takes_money_out_before_the_first_money(self):
        self.open_company()
        number = self.enter(PR02, client_id="FW3001", asker="Anselm Greyfold")
        self.assertIn("Waiting for the first money", self.requests.checks(self.requests.one(number))[0].reason)


class ArrivedTest(MoneyTest):
    def test_inc02_the_price_of_the_day(self):
        before = self.worth("AC1030-1")
        money = self.arrived("AC1030-1", 5000, "The Penrose Hill Trust")
        self.assertEqual((money["state"], money["first"]), (BOOKED, 0))
        self.assertAlmostEqual(self.worth("AC1030-1"), before + 5000, delta=pounds("0.01"))
        kinds = [line["kind"] for line in self.book.lines(cause=f"Money in {money['row']}")]
        self.assertEqual(kinds, ["Money in", "Money in", "Units bought", "Units bought"])
        self.book_is_right()

    def test_inc04_tax_relief_is_expected_and_not_in_the_value(self):
        before = self.worth("AC1009-1")
        self.arrived("AC1009-1", 1000, "Sir Alastair Penhallow")
        self.assertAlmostEqual(self.worth("AC1009-1"), before + 1000, delta=pounds("0.01"))
        self.assertEqual(self.tool.money_in.relief_expected("AC1009-1"), pounds(250))
        self.assertEqual(self.tool.money_in.relief_expected("AC2001-1"), 0)

    def test_x30_what_waits_for_a_person(self):
        first = self.arrived("AC2001-1", 15000, "Priya Nambiar")
        second = self.arrived("AC2001-1", 5001, "Priya Nambiar")
        stranger = self.arrived("AC2001-1", 1000, "Gordon Blackmoor")
        self.assertEqual([row["state"] for row in (first, second, stranger)], [BOOKED, WAITS, WAITS])
        self.assertIn("20,001.00 pounds in this tax year. The limit is 20,000 pounds (document 06)", second["why"])
        self.assertIn("Payments before 31 December 2026 are not counted here. Ask the client if you are not sure.", second["why"])
        self.assertIn("Gordon Blackmoor", stranger["why"])
        self.refused("can only be sent back", self.tool.money_in.use, second["row"], *LEADER)
        self.assertEqual(self.tool.money_in.one(second["row"])["state"], WAITS)
        self.assertEqual(self.in_pot("outside", "AC2001-1"), self.opening_and(-15000))
        exactly = self.arrived("AC2001-1", 5000, "Priya Nambiar")
        self.assertEqual(exactly["state"], BOOKED)

    def opening_and(self, more):
        return next(line["pounds"] for line in self.book.lines(account="AC2001-1") if line["pot"] == "outside") + more

    def test_the_smallest_payments(self):
        """The ISA: 500 at once or 25 each month. The pension: 1,000 or 50, without the tax relief. The first money of an Investment Account: 1,000."""
        for account, sender, amount, monthly, state in (
                ("AC2001-1", "Priya Nambiar", "499.99", False, WAITS), ("AC2001-1", "Priya Nambiar", 500, False, BOOKED), ("AC2001-1", "Priya Nambiar", 25, True, BOOKED),
                ("AC2001-1", "Priya Nambiar", "24.99", True, WAITS), ("AC1009-1", "Alastair Penhallow", "999.99", False, WAITS), ("AC1009-1", "Alastair Penhallow", 1000, False, BOOKED),
                ("AC1009-1", "Alastair Penhallow", 50, True, BOOKED), ("AC1009-1", "Alastair Penhallow", "49.99", True, WAITS), ("AC1030-1", "The Penrose Hill Trust", 10, False, BOOKED)):
            self.assertEqual(self.arrived(account, amount, sender, monthly=monthly)["state"], state, (account, amount, monthly))
        self.open_company()
        small = self.arrived(COMPANY, "999.99", "Greyfold Pumps Ltd")
        self.assertEqual((small["state"], self.book.account(COMPANY)["status"]), (WAITS, "Waiting for the first money"))
        self.assertIn("1,000 pounds", small["why"])

    def test_the_limits_of_a_pension(self):
        """60,000 with the tax relief. After the client took money out: 10,000."""
        self.assertEqual(self.arrived("AC1009-1", 48000, "Alastair Penhallow")["state"], BOOKED)
        over = self.arrived("AC1009-1", 1000, "Alastair Penhallow")
        self.assertEqual(over["state"], WAITS)
        self.tool.money_in.use(over["row"], *LEADER)
        self.assertIn("61,250.00 pounds in this tax year. The limit is 60,000 pounds", over["why"])
        self.assertEqual(self.arrived("AC1001-1", 8000, "Harriet Colwell")["state"], BOOKED)
        after = self.arrived("AC1001-1", 1000, "Harriet Colwell")
        self.assertIn("11,250.00 pounds in this tax year. The limit is 10,000 pounds", after["why"])

    def test_the_numbers_of_the_next_tax_year_are_not_known_yet(self):
        self.now = datetime(2027, 4, 6, 10)
        money = self.arrived("AC2001-1", 500, "Priya Nambiar", day=date(2027, 4, 6))
        self.assertEqual((money["state"], money["why"]), (WAITS, "Core admin has no limit for the tax year from 6 April 2027 yet."))

    def test_a_person_decides_about_money_that_waits(self):
        waits = self.arrived("AC2001-1", 600, "P Nambiar")
        self.assertEqual(waits["state"], WAITS)
        self.refused("Only the Customer Services team leader", self.tool.money_in.use, waits["row"], *HOLLIS)
        self.tool.money_in.use(waits["row"], *LEADER)
        self.assertEqual(self.tool.money_in.one(waits["row"])["state"], BOOKED)
        self.refused("already done", self.tool.money_in.use, waits["row"], *LEADER)
        stranger = self.arrived("AC2001-1", 1000, "Gordon Blackmoor")
        lines = len(self.book.lines())
        self.tool.money_in.send_back(stranger["row"], *LEADER)
        self.assertEqual((self.tool.money_in.one(stranger["row"])["state"], len(self.book.lines())), (SENT_BACK, lines))
        self.refused("already done", self.tool.money_in.use, stranger["row"], *LEADER)

    def test_who_and_what_can_be_entered(self):
        self.refused("Only the Payments Manager", self.arrived, "AC2001-1", 1000, "Priya Nambiar", *LEADER)
        self.refused("more than zero", self.arrived, "AC2001-1", 0, "Priya Nambiar")
        self.refused("not after today", self.arrived, "AC2001-1", 1000, "Priya Nambiar", day=date(2027, 1, 5))
        self.refused("There is no open account with this number", self.arrived, "AC9999-1", 1000, "Priya Nambiar")
        self.refused("There is no open account with this number", self.arrived, "AC2006-1", 1000, "Priya Nambiar")
        self.refused("Write from whom", self.arrived, "AC2001-1", 1000, " ")

    def test_the_same_money_is_not_entered_twice(self):
        self.arrived("AC2001-1", 1000, "Priya Nambiar")
        self.refused("entered before", self.arrived, "AC2001-1", 1000, "priya nambiar")
        self.assertEqual(self.arrived("AC2001-1", 1000, "Priya Nambiar", again=True)["state"], BOOKED)

    def test_without_a_right_price_nothing_is_booked(self):
        self.tool.database.rows("SELECT 1")
        with self.tool.database.change() as db:
            db.execute("UPDATE prices SET used = 0 WHERE day = '2027-01-04'")
        self.refused("is not right today", self.arrived, "AC2001-1", 1000, "Priya Nambiar")
        self.assertEqual(self.tool.money_in.all(), [])

    def test_without_an_option_it_stays_as_cash(self):
        self.tool.onboarding.open_practice_company(self.tool.crm, self.now.date(), option=None)
        self.tool.run()
        self.arrived(COMPANY, 5000, "Greyfold Pumps Ltd")
        self.assertEqual((self.book.account(COMPANY)["cash"], self.worth(COMPANY)), (5000, 5000))
        self.assertEqual([row["number"] for row in self.tool.money_in.without_option()], [COMPANY])
        self.refused("Steady, Balanced or Growth", self.tool.money_in.choose_option, COMPANY, "Gold", "service")
        self.tool.money_in.choose_option(COMPANY, "Steady", "service")
        self.assertEqual(self.book.account(COMPANY)["units"], pounds("4158.3500"))
        self.refused("already done", self.tool.money_in.choose_option, COMPANY, "Growth", "service")
        self.book_is_right()

    def test_money_in_ends_the_first_approval_for_everything(self):
        number = self.enter(PR03, amount=None, everything=True)
        self.assertIsNone(self.approvals.approve(number, *LEADER))
        self.assertEqual(len(self.approvals.valid(self.requests.one(number))), 1)
        self.arrived("AC1004-1", 1000, "Owen Prytherch")
        self.assertEqual(self.approvals.valid(self.requests.one(number)), [])


class MoneyPagesTest(AppTest):
    def test_payments_enters_it_and_the_team_leader_decides(self):
        payments, leader, service = (self.sign_in(name) for name in ("payments", "teamleader", "service"))
        fields = {"account": "AC2001-1", "day": "2027-01-04", "amount": "1,000.00", "sender": "Gordon Blackmoor"}
        self.assertIn("Money that came in", words(payments.get("/payments")))
        page = words(payments.post("/money-in", data=fields))
        self.assertIn("Waits for the team leader", page)
        self.assertEqual(service.post("/money-in", data=fields).status_code, 404)
        self.assertIn("1,000.00 pounds for Priya Nambiar", words(leader.get("/")))
        page = leader.get("/money-in/1")
        self.assertIn("Gordon Blackmoor", words(page))
        self.assertIn('action="/money-in/1/use"', page.text)
        self.assertNotIn('action="/money-in/1/use"', service.get("/money-in/1").text)
        self.assertEqual(service.post("/money-in/1/use").status_code, 404)
        leader.post("/money-in/1/send-back")
        self.assertIn("To send back", words(payments.get("/payments")))
        self.assertNotIn("1,000.00 pounds for Priya Nambiar", words(leader.get("/")))
        self.assertEqual(self.sign_in("analyst").get("/money-in/1").status_code, 403)

    def test_the_account_page(self):
        payments, service = self.sign_in("payments"), self.sign_in("service")
        payments.post("/money-in", data={"account": "AC1009-1", "day": "2027-01-04", "amount": "1000", "sender": "Alastair Penhallow"})
        page = words(service.get("/accounts/AC1009-1"))
        self.assertIn("Tax relief expected 250.00 pounds", page)
        self.assertIn("Money in, 1,000.00 pounds", page)
        self.tool.onboarding.open_practice_company(self.tool.crm, self.now.date(), option=None)
        self.tool.run()
        self.assertIn("Waiting for the first money", words(service.get(f"/accounts/{COMPANY}")))
        payments.post("/money-in", data={"account": COMPANY, "day": "2027-01-04", "amount": "5000", "sender": "Greyfold Pumps Ltd"})
        self.assertIn("Greyfold Pumps Ltd has 5,000.00 pounds of cash", words(service.get("/")))
        service.post(f"/accounts/{COMPANY}/option", data={"option": "Balanced"})
        self.assertIn("Balanced", words(service.get(f"/accounts/{COMPANY}")))

    def test_every_page_opens_for_a_new_account(self):
        self.tool.onboarding.open_practice_company(self.tool.crm, self.now.date(), option=None)
        self.tool.run()
        for name in ("service", "payments", "mlro"):
            browser = self.sign_in(name)
            for address in ("/", "/accounts", f"/accounts/{COMPANY}", "/requests", "/charges", "/mistakes"):
                self.assertEqual(browser.get(address).status_code, 404 if (name, address) == ("mlro", "/mistakes") else 200, (name, address))

    def test_the_payments_manager_sends_money_back(self):
        payments, leader = self.sign_in("payments"), self.sign_in("teamleader")
        payments.post("/money-in", data={"account": "ac2001-1", "day": "2027-01-04", "amount": "1000", "sender": "Gordon Blackmoor"})
        leader.post("/money-in/1/send-back")
        self.assertIn("1 payment in to send back", words(payments.get("/")))
        self.tool.switches.stop("payments", PAYMENTS_MANAGER)
        self.assertEqual(payments.post("/money-in/1/was-sent-back").status_code, 409)
        self.tool.switches.switch_on("payments", PAYMENTS_MANAGER, "It was a test")
        self.tool.switches.switch_on("headservice", HEAD_OF_SERVICE, "It was a test")
        payments.post("/money-in/1/was-sent-back")
        self.assertEqual(self.tool.money_in.one(1)["state"], "Sent back")
        self.assertEqual(self.book.lines(cause="Money in 1"), [])

    def test_the_page_money_in(self):
        payments, leader = self.sign_in("payments"), self.sign_in("teamleader")
        for amount, sender in (("20001", "Priya Nambiar"), ("1000", "Gordon Blackmoor")):
            payments.post("/money-in", data={"account": "AC2001-1", "day": "2027-01-04", "amount": amount, "sender": sender})
        page = words(leader.get("/money-in"))
        self.assertIn("20,001.00", page)
        self.assertIn("Gordon Blackmoor", page)
        self.assertNotIn("/money-in/1/use", leader.get("/money-in/1").text)
        self.assertIn("/money-in/1/send-back", leader.get("/money-in/1").text)
        self.assertIn("/money-in/2/use", leader.get("/money-in/2").text)
        leader.post("/money-in/1/send-back")
        self.assertIn("/money-in/1/was-sent-back", payments.get("/money-in").text)
        self.assertNotIn("/money-in/1/was-sent-back", leader.get("/money-in").text)
        for name, status in (("headservice", 200), ("service", 404), ("mlro", 404), ("headcompliance", 404)):
            self.assertEqual((name, self.sign_in(name).get("/money-in").status_code, self.sign_in(name).get("/money-in/1").status_code), (name, status, status))

    def test_the_practice_company_only_in_the_test_copy(self):
        self.assertEqual(self.sign_in("payments").post("/tests/onboarding").status_code, 404)
        self.assertIsNone(self.book.account(COMPANY))


if __name__ == "__main__":
    unittest.main()
