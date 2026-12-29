"""every figure shows its steps."""
import unittest
from datetime import date

from helpers import AppTest, ToolTest, pounds, words

from app import practice, sums
from app.rules import RulesMissing

DAY = date(2027, 1, 4)


class SumTest(unittest.TestCase):
    def test_all_40_practice_sums_match(self):
        """The answers were worked out in two other ways."""
        rows = practice.run_sums()
        self.assertEqual(len(rows), 40)
        self.assertEqual([row for row in rows if not row["passed"]], [])

    def test_the_steps_end_with_the_result(self):
        found = sums.monthly_charge(pounds("99999"), "Personal Pension", date(2026, 12, 31))
        self.assertEqual(found.result, pounds("37.49"))
        self.assertEqual([(step.what, step.how, step.result) for step in found.steps], [
            ("Part of the money up to 100,000", "99,999.00 x 0.45%", "449.9955"),
            ("One month", "449.9955 / 12 = 37.4996, rounded down to a penny", "37.49")])
        self.assertIn("07 Fees and charges", found.source)
        self.assertIn("version 6", found.source)

    def test_each_part_of_the_money_has_its_own_step(self):
        found = sums.yearly_charge(pounds("510000"), "Investment Account", DAY)
        self.assertEqual([step.result for step in found.steps], ["400.00", "1,200.00", "15.00", "1,615.00"])

    def test_pension_tax_step_by_step(self):
        found = sums.pension_tax(pounds("10000"), "1257L", DAY)
        self.assertEqual((found.tax_free, found.tax, found.result), (pounds("2500"), pounds("1952.67"), pounds("8047.33")))
        self.assertEqual([step.result for step in found.steps], ["2,500.00", "7,500.00", "0.00", "628.334", "1,324.332", "1,952.67", "8,047.33"])

    def test_a_first_payment_without_a_tax_code_uses_the_emergency_code(self):
        self.assertEqual(sums.pension_tax(pounds("10000"), None, DAY).tax, pounds("1952.67"))

    def test_the_other_flat_codes(self):
        for code, tax in {"D0": "1200.00", "D1": "1350.00", "BR": "600.00"}.items():
            self.assertEqual(sums.pension_tax(pounds("4000"), code, DAY).tax, pounds(tax))

    def test_codes_that_the_tool_does_not_know(self):
        for code in ("K475", "S1257L", "C1257L", "1257", "L", "", "1257M1"):
            with self.subTest(code), self.assertRaises(sums.DoesNotFit):
                sums.pension_tax(pounds("4000"), code, DAY)

    def test_a_tax_year_without_numbers(self):
        sums.pension_tax(pounds("4000"), "1257L", date(2027, 4, 5))
        with self.assertRaises(RulesMissing):
            sums.pension_tax(pounds("4000"), "1257L", date(2027, 4, 6))

    def test_a_tax_month_goes_from_the_6th_to_the_5th(self):
        self.assertEqual(sums.tax_month(date(2027, 1, 5)), (date(2026, 12, 6), date(2027, 1, 5)))
        self.assertEqual(sums.tax_month(date(2027, 1, 6)), (date(2027, 1, 6), date(2027, 2, 5)))
        self.assertEqual(sums.tax_month(date(2026, 12, 6)), (date(2026, 12, 6), date(2027, 1, 5)))

    def test_the_due_date_shows_the_days_that_do_not_count(self):
        found = sums.due_date(date(2026, 12, 24), "Stocks and Shares ISA")
        self.assertEqual(found.result, date(2026, 12, 31))
        self.assertIn("25 December 2026", " ".join(step.how for step in found.steps))
        self.assertIn("28 December 2026", " ".join(step.how for step in found.steps))


class OpenChargeTest(ToolTest):
    def test_the_december_charge_of_each_account(self):
        found = [self.tool.charges.open(row["number"], DAY) for row in self.book.accounts()]
        self.assertEqual(sum(charge.sum.result for charges in found for charge in charges), pounds("2456.74"))
        self.assertEqual([len(charges) for charges in found].count(1), 38)
        self.assertEqual(self.tool.charges.open("AC2006-1", DAY), [])


class PagesTest(AppTest):
    def test_the_value_and_the_charge_have_a_why(self):
        page = self.sign_in("handler1").get("/accounts/AC1003-1").text
        self.assertGreaterEqual(page.count("<summary>Why?</summary>"), 2)
        text = words(page)
        for step in ("83,332.5000 units x 1.2024 pounds", "Charge for December 2026", "449.9955 / 12 = 37.4996, rounded down to a penny 37.49",
                     "07 Fees and charges, version 6"):
            self.assertIn(step, text)

    def test_the_payments_manager_runs_the_sums_and_reads_the_report(self):
        browser = self.sign_in("payments")
        self.assertIn("No run yet", words(browser.get("/tests")))
        page = words(browser.post("/tests/run", data={"set": "sums"}))
        self.assertIn("40 of 40", page)
        self.assertIn("No AI model was used", page)
        self.assertIn("S14 Monthly charge 37.49 37.49 Pass", page)
        self.assertEqual(self.sign_in("payments").get("/tests").text.count(">Pass<"), 40)

    def test_a_wrong_sum_is_shown_as_fail(self):
        row = practice.marked("S99", "Value", pounds("1.00"), pounds("1.01"))
        self.assertEqual((row["passed"], row["expected"], row["actual"]), (False, "1.00", "1.01"))

    def test_only_the_payments_manager_opens_the_tests(self):
        for name in ("service", "teamleader", "headcompliance", "admin"):
            browser = self.sign_in(name)
            self.assertIn(browser.get("/tests").status_code, (403, 404), name)
            self.assertIn(browser.post("/tests/run", data={"set": "sums"}).status_code, (403, 404), name)

    def test_without_the_tests_folder_only_the_tests_page_misses_it(self):
        folder, practice.TESTS = practice.TESTS, self.folder / "gone"
        self.addCleanup(setattr, practice, "TESTS", folder)
        browser = self.sign_in("payments")
        self.assertIn("The tests folder is not there", words(browser.post("/tests/run", data={"set": "sums"})))
        self.assertIn("64,128.00", words(browser.get("/accounts/AC1001-1")))


if __name__ == "__main__":
    unittest.main()
