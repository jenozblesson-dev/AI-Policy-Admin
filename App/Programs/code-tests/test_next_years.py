"""X52 and X53: a day for which rules.json has no value yet, such as the tax year from 6 April 2027, or a year without bank holidays. A missing value stops
only what needs it. The bank holidays are known until the end of 2029, so these tests use a list that ends in 2027."""
import unittest
from datetime import date, datetime
from unittest.mock import patch

from helpers import AppTest, holidays_end_in_2027, new_values, pounds, words
from test_payments import HOLLIS, LEADER, PR02, PR03, PR05, PR12

from app import rules
from app.database import NotPossible
from app.dates import days_between, is_working_day
from app.money_in import BOOKED, SENT_BACK, WAITS
from app.rules import ends
from app.ten_checks import READY, SERVICE

PAGES = ["/", "/accounts", "/requests", "/approvals", "/payments", "/money-in", "/charges", "/mistakes", "/done", "/stops", "/tests"]


class NextYearsTest(AppTest):
    TAX = {name: rules.rule(name, "2027-01-04") for name in ("income_tax_for_one_month", "emergency_tax_code", "isa_year", "pension_year")}

    def go(self, *when):
        """The practice prices end in February 2027, so the ones of the first day go on. The daily work of the days between is left out, to save time."""
        same = self.tool.feed(date(2027, 1, 4))
        self.tool.feed = lambda day: same
        self.now = datetime(*when)
        with self.tool.database.change() as db:
            for day in days_between(date(2027, 1, 5), self.now.date())[:-1]:
                db.executemany("INSERT OR IGNORE INTO jobs VALUES (?, ?)", [(f"{day}", "Load the prices"), (f"{day}", "Check the money book")])
        self.tool.run()

    def enter(self, start, **more):
        return self.tool.requests.enter("service", **(start | more))

    def stage(self, number):
        return self.tool.requests.stage(self.tool.requests.one(number))

    def approve(self, number):
        return self.tool.approvals.approve(number, *LEADER)

    def refused(self, work, *given):
        with self.assertRaises(NotPossible) as problem:
            work(*given)
        self.assertIn("Rules need checking", str(problem.exception))

    def sent(self, number):
        return {(message["kind"], message["state"]) for message in self.tool.messages.all(request=number)}

    def every_page_opens(self):
        addresses = PAGES + [f"/accounts/{row['number']}" for row in self.book.accounts()] + [f"/requests/{row['number']}" for row in self.tool.requests.open()]
        for name in ("service", "teamleader", "headservice", "payments", "headcompliance", "mlro"):
            browser = self.sign_in(name)
            self.assertEqual([address for address in addresses if browser.get(address).status_code not in (200, 404)], [], name)

    def test_after_6_april_only_tax_and_yearly_limits_wait(self):
        before = self.enter(PR05)
        self.go(2027, 4, 7, 10)
        isa, investment, pension, new_account = self.enter(PR02), self.enter(PR03, amount=pounds(1000)), self.enter(PR05, amount=pounds(900)), self.enter(PR12)
        self.assertEqual([self.stage(number) for number in (isa, investment, pension, before)], [READY, READY, SERVICE, SERVICE])
        self.assertIn("Rules need checking", next(check.reason for check in self.tool.requests.checks(self.tool.requests.one(pension)) if check.no == 6))
        for number in (isa, investment, pension, new_account):
            self.assertIn(("N1", "Sent"), self.sent(number))
        self.assertIn(("N3", "Sent"), self.sent(new_account))
        self.approve(isa)
        self.approve(investment)
        self.refused(self.approve, pension)
        self.every_page_opens()

    def pay_in(self, account, amount, sender, day=date(2027, 4, 7)):
        return self.tool.money_in.one(self.tool.money_in.enter(account, day, pounds(amount), sender, *HOLLIS))

    def test_money_waits_for_a_limit_that_nobody_has_entered(self):
        self.go(2027, 4, 7, 10)
        browser = self.sign_in("teamleader")
        rows = [self.pay_in(account, 1000, sender) for account, sender in (("AC2001-1", "Priya Nambiar"), ("AC1009-1", "Alastair Penhallow"))]
        for found in rows:
            self.assertEqual((found["state"], found["why"]), (WAITS, "Core admin has no limit for the tax year from 6 April 2027 yet."))
            page = words(browser.get(f"/money-in/{found['row']}"))
            self.assertIn("Core admin has no limit for the tax year from 6 April 2027 yet.", page)
            self.assertIn("The client asks for it back", page)
            self.assertNotIn("Put it into the account", page)
            with self.assertRaisesRegex(NotPossible, "no limit for the tax year"):
                self.tool.money_in.use(found["row"], *LEADER)
        self.tool.run()
        self.assertEqual(self.tool.money_in.one(rows[0]["row"])["state"], WAITS)
        self.tool.money_in.send_back(rows[1]["row"], *LEADER)
        self.assertEqual(self.pay_in("AC1004-1", 1000, "Owen Prytherch")["state"], BOOKED)

    def test_the_example_as_agreed(self):
        """The first half of X52. The other half is test_a_due_date_in_a_year_without_bank_holidays and the one after it."""
        self.go(2027, 4, 6, 10)
        day = date(2027, 4, 6)
        rows = [self.pay_in(account, 1000, sender, day) for account, sender in (("AC1002-1", "Daniel Oduya"), ("AC1003-1", "Margaret Tilbrook"), ("AC1004-1", "Owen Prytherch"))]
        self.assertEqual([found["state"] for found in rows], [WAITS, WAITS, BOOKED])
        self.assertEqual([self.tool.money_in.check(account, pounds(1000), day)["answer"] for account in ("AC1002-1", "AC1003-1", "AC1004-1")], ["limit_not_known", "limit_not_known", "fine"])
        for found in rows[:2]:
            with self.assertRaises(NotPossible):
                self.tool.money_in.use(found["row"], *LEADER)
        with new_values("2027-04-06", isa_year=20000, pension_year=60000):
            self.tool.run()
            self.assertEqual([self.tool.money_in.one(found["row"])["state"] for found in rows], [BOOKED] * 3)

    def test_the_money_is_checked_again_when_the_limit_is_there(self):
        self.go(2027, 4, 7, 10)
        fine, stranger, too_much = self.pay_in("AC1009-1", 1000, "Alastair Penhallow"), self.pay_in("AC2001-1", 1000, "Gordon Blackmoor"), self.pay_in("AC2001-1", 20001, "Priya Nambiar")
        with new_values("2027-04-06", isa_year=20000, pension_year=60000):
            for _ in range(2):
                self.tool.run()
            now = [self.tool.money_in.one(found["row"]) for found in (fine, stranger, too_much)]
            self.assertEqual([found["state"] for found in now], [BOOKED, WAITS, WAITS])
            self.assertRegex(now[1]["why"], "^[^.]*Gordon Blackmoor")
            self.assertNotIn("no limit", now[1]["why"])
            self.assertIn("The limit is 20,000 pounds", now[2]["why"])
            self.assertIn("Put it into the account", words(self.sign_in("teamleader").get(f"/money-in/{stranger['row']}")))
        self.assertEqual(len([line for line in self.book.lines(account="AC1009-1", pot="outside") if line["day"] == "2027-04-07"]), 1)

    def test_x53_a_decision_in_the_same_moment(self):
        """The team leader decides after the tool has read the waiting money, and before the tool books it."""
        self.go(2027, 4, 7, 10)
        money_in, looks = self.tool.money_in, self.tool.money_in.limit_is_missing
        back, used = self.pay_in("AC1009-1", 1000, "Alastair Penhallow"), self.pay_in("AC2001-1", 1000, "Priya Nambiar")
        decisions = {"AC1009-1": lambda: money_in.send_back(back["row"], *LEADER), "AC2001-1": lambda: money_in.use(used["row"], *LEADER)}

        def then_somebody_decides(account, arrived):
            answer, decide = looks(account, arrived), decisions.pop(account["number"], None)
            if decide:
                decide()
            return answer
        with new_values("2027-04-06", isa_year=20000, pension_year=60000), patch.object(money_in, "limit_is_missing", then_somebody_decides):
            money_in.check_again()
            money_in.check_again()
        self.assertEqual(decisions, {})
        self.assertEqual([money_in.one(found["row"])["state"] for found in (back, used)], [SENT_BACK, BOOKED])
        self.assertEqual([len([line for line in self.book.lines(account=number, pot="outside") if line["day"] == "2027-04-07"]) for number in ("AC1009-1", "AC2001-1")], [0, 1])

    def test_x53_a_question_changes_nothing(self):
        with self.tool.database.change() as db:
            db.execute("UPDATE accounts SET status = 'Closed' WHERE number = 'AC1004-1'")
        before = (self.tool.money_in.all(), self.book.lines())
        april = date(2027, 4, 6)
        small, closed = self.tool.money_in.check("AC2001-1", pounds(1), april), self.tool.money_in.check("AC1004-1", pounds(1000), april)
        self.assertEqual((small["answer"], closed["answer"]), ("below_smallest", "no_open_account"))
        self.assertRegex(small["words"], "smallest.*no limit for the tax year")
        self.assertEqual((self.tool.money_in.all(), self.book.lines()), before)

    def test_the_answer_for_the_payments_tool(self):
        """A name with its words, never an error."""
        def answer(account, amount, day=date(2027, 1, 4), monthly=False):
            return self.tool.money_in.check(account, pounds(amount), day, monthly)
        april = date(2027, 4, 6)
        self.assertEqual(answer("AC2001-1", 1000), {"answer": "fine", "words": ""})
        for given, name, says in ((("AC1009-1", "999.99"), "below_smallest", "1,000"), (("AC2001-1", 20001), "isa_year", "20,000"), (("AC1009-1", 50000), "pension_year", "60,000"),
                                  (("AC1001-1", 9000), "pension_year", "10,000"), (("AC2001-1", 1000, april), "limit_not_known", "6 April 2027"), (("AC1009-1", 1000, april), "limit_not_known", "6 April 2027"),
                                  (("AC9999-1", 1000), "no_open_account", "")):
            found = answer(*given)
            self.assertEqual(found["answer"], name, given)
            self.assertIn(says, found["words"])
        self.assertEqual(answer("AC1004-1", 1000, april)["answer"], "fine")
        both = answer("AC2001-1", 1, april)
        self.assertEqual(both["answer"], "below_smallest")
        self.assertIn("no limit for the tax year", both["words"])

    def test_the_lower_allowance_after_a_first_withdrawal_has_no_end(self):
        """This rule has a value, so the money goes in."""
        self.go(2027, 4, 7, 10)
        self.assertEqual(self.pay_in("AC1001-1", 1000, "Harriet Colwell")["state"], BOOKED)

    def test_a_due_date_in_a_year_without_bank_holidays(self):
        """10 working days after 20 December 2027. One such request once closed the start page for everybody."""
        with holidays_end_in_2027():
            self.go(2027, 12, 20, 10)
            with new_values("2027-04-06", **self.TAX):
                pension, isa = self.enter(PR05), self.enter(PR02)
                self.every_page_opens()
                request, browser = self.tool.requests.one(pension), self.sign_in("service")
                self.assertRegex(words(browser.get(f"/requests/{pension}")), "Due Not known yet: the list of bank holidays ends on 31 December 2027.")
                self.assertIn("Not known yet: the list of bank holidays ends on 31 December 2027.", words(browser.get("/requests")))
                self.assertIn("We do not know yet when it is due", words(browser.get("/")))
                self.assertEqual((self.stage(pension), self.tool.requests.days_late(request, date(2027, 12, 20)), self.sent(pension)), (SERVICE, 0, set()))
                with self.assertRaisesRegex(NotPossible, "Not known yet: the list of bank holidays ends on 31 December 2027"):
                    self.approve(pension)
                self.assertEqual(self.sent(isa), {("N1", "Sent")})
                self.approve(isa)
        # Then somebody enters the bank holidays of 2028 and 2029
        with new_values("2027-04-06", **self.TAX):
            self.tool.run()
            self.assertEqual((self.stage(pension), self.sent(pension)), (READY, {("N1", "Sent")}))
            self.assertIsNone(self.tool.requests.what_was_settled(pension))
            self.approve(pension)

    def test_in_a_year_without_bank_holidays_people_can_still_read(self):
        """No job runs and no money moves until somebody has entered them."""
        with holidays_end_in_2027():
            old, waits = self.enter(PR02), self.enter(PR03, amount=pounds(500))
            self.go(2027, 12, 30, 10)
            late = self.enter(PR03)
            self.now = datetime(2028, 1, 4, 10)
            again = self.enter(PR03)
            self.tool.run()
            self.assertEqual(self.tool.database.rows("SELECT * FROM jobs WHERE day > '2027-12-31'"), [])
            self.every_page_opens()
            for name in ("service", "payments", "mlro"):
                self.assertIn("No job runs and no money moves", words(self.sign_in(name).get("/")))
            self.refused(self.approve, waits)
            self.assertGreater(self.tool.requests.days_late(self.tool.requests.one(old), date(2028, 1, 4)), 200)
            failed = {check.no: check.reason for check in self.tool.requests.checks(self.tool.requests.one(again)) if check.state == "Not passed"}
            self.assertIn(late, failed[10])  # 3 working days, as far as anybody knows, so a person asks

    def test_the_payments_manager_is_told_in_good_time(self):
        """6 months before the bank holidays end, and 2 months before the tax numbers end."""
        browser, other = self.sign_in("payments"), self.sign_in("teamleader")
        self.assertNotIn("Please add the ne", words(browser.get("/")))
        tax, holidays = "The tax numbers and yearly limits end on 5 April 2027. Please add the new ones.", "The list of bank holidays ends on 31 December 2027. Please add the next years from GOV.UK."
        with holidays_end_in_2027():
            for when, told in (((2027, 2, 5), []), ((2027, 2, 6), [tax]), ((2027, 4, 20), [tax]), ((2027, 6, 30), [tax]), ((2027, 7, 1), [tax, holidays])):
                self.now = datetime(*when, 10)
                page = words(browser.get("/"))
                self.assertEqual([line for line in (tax, holidays) if line in page], told, when)
                self.assertNotIn("Please add the ne", words(other.get("/")))
        with new_values("2027-04-06", **self.TAX):
            self.assertNotIn("Please add the ne", words(browser.get("/")))

    def test_the_bank_holidays_of_2028_and_2029(self):
        for day in ("2028-01-03", "2028-04-14", "2028-04-17", "2028-12-26", "2029-01-01", "2029-03-30", "2029-04-02", "2029-12-26"):
            self.assertFalse(is_working_day(date.fromisoformat(day)), day)
        self.assertTrue(is_working_day(date(2029, 12, 31)))
        self.assertEqual((ends("bank_holidays_england", date(2027, 1, 4)), ends("isa_year", date(2027, 5, 1)), ends("days_isa", date(2027, 1, 4))), ("2030-01-01", "2027-04-06", None))


if __name__ == "__main__":
    unittest.main()
