"""every account is in one money book that adds up."""
import sqlite3
import unittest
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal

from helpers import FIRST_DAY, ToolTest, pounds

from app.book import Book, Line, NotRight
from app.prices import NoPrice

DAY = FIRST_DAY.date()
OPENING_DAY = date(2026, 12, 31)


class StartingDataTest(ToolTest):
    def test_there_are_38_open_accounts_and_one_closed_one(self):
        rows = self.book.accounts()
        self.assertEqual([row["status"] for row in rows].count("Open"), 38)
        self.assertEqual([row["client_id"] for row in rows if row["status"] == "Closed"], ["FW2006"])
        self.assertNotIn("FW1016", {row["client_id"] for row in rows})

    def test_the_totals_of_x2(self):
        for day, total in ((OPENING_DAY, "9250999.00"), (DAY, "9247848.00")):
            values = [self.tool.value(row["number"], day).result for row in self.book.accounts()]
            self.assertEqual(sum(values), pounds(total), day)

    def test_the_totals_of_each_product(self):
        totals = {}
        for row in self.book.accounts():
            number, value = totals.get(row["product"], (0, 0))
            if row["status"] == "Open":
                totals[row["product"]] = (number + 1, value + self.tool.value(row["number"], OPENING_DAY).result)
        self.assertEqual(totals, {"Personal Pension": (6, 688999), "Stocks and Shares ISA": (5, 149500), "Investment Account": (27, 8412500)})

    def test_a_book_from_before_version_1_21_still_opens(self):
        """Its saved sums have no column for what counts. Everything stands in their rule, and stays as it is."""
        with closing(sqlite3.connect(self.tool.database.file)) as db, db:
            db.execute("ALTER TABLE reasons DROP COLUMN counts")
            db.execute("INSERT INTO reasons VALUES (1, 9, 'Tax', '1.00', '[]', 'The whole rule.', '07 Fees')")
        for _ in range(2):
            (name, found), = [one for one in Book(self.tool.database).why(1) if one[0] == "Tax"]
            self.assertEqual((name, found.whole_rule, found.counts), ("Tax", "The whole rule.", ()))

    def test_the_value_is_units_times_the_price_of_the_day(self):
        self.assertEqual(self.tool.value("AC1001-1", DAY).result, pounds("64128.00"))
        self.assertEqual(self.tool.value("AC2006-1", DAY).result, 0)

    def test_an_account_has_its_option_units_cash_and_status(self):
        row = self.book.account("AC1001-1")
        self.assertEqual((row["product"], row["option"], row["units"], row["cash"], row["status"], row["opened"]),
                         ("Personal Pension", "Steady", Decimal("53333.3333"), 0, "Open", "2019-03-11"))

    def test_loading_twice_changes_nothing(self):
        before = self.book.lines()
        self.open()
        self.tool.run(FIRST_DAY)
        self.assertEqual(self.book.lines(), before)
        self.assertEqual(len({line["movement"] for line in before}), 38)


class MovementTest(ToolTest):
    SOLD = [Line("AC1009-1", "investments", pounds("-10000.00"), pounds("-8316.7000"), pounds("1.2024")),
            Line("AC1009-1", "cash", pounds("10000.00"))]

    def write(self, lines, kind="Units sold"):
        with self.tool.database.change() as db:
            return self.book.write(db, FIRST_DAY, kind, "A test", lines)

    def test_a_movement_is_saved_with_all_its_lines(self):
        number = self.write(self.SOLD)
        lines = self.book.lines(movement=number)
        self.assertEqual(sum(line["pounds"] for line in lines), 0)
        self.assertEqual([(line["pot"], line["pounds"], line["units"], line["price"]) for line in lines],
                         [("investments", pounds("-10000"), pounds("-8316.7"), pounds("1.2024")), ("cash", pounds("10000"), 0, None)])
        self.assertEqual((self.book.account("AC1009-1")["units"], self.book.account("AC1009-1")["cash"]), (pounds("250016.6333"), pounds("10000")))

    def test_lines_that_do_not_add_up_are_not_saved_at_all(self):
        before = self.book.lines(), self.book.accounts()
        for wrong in ([self.SOLD[0], Line("AC1009-1", "cash", pounds("9999.99"))], [self.SOLD[0]], []):
            with self.assertRaises(NotRight):
                self.write(wrong)
        self.assertEqual((self.book.lines(), self.book.accounts()), before)

    def test_what_a_movement_can_never_hold(self):
        cases = {
            "part of a penny": [Line("AC1009-1", "cash", pounds("0.005")), Line("AC1009-1", "outside", pounds("-0.005"))],
            "a pot that does not exist": [Line("AC1009-1", "savings", pounds("1")), Line("AC1009-1", "outside", pounds("-1"))],
            "an account that does not exist": [Line("AC9999-1", "cash", pounds("1")), Line("AC1009-1", "outside", pounds("-1"))],
            "a rounded computer number": [Line("AC1009-1", "cash", 0.1), Line("AC1009-1", "outside", -0.1)],
            "units in a pot of money": [Line("AC1009-1", "cash", pounds("1"), pounds("1"), pounds("1")), Line("AC1009-1", "outside", pounds("-1"))],
            "more units than there are": [Line("AC1009-1", "investments", pounds("-1"), pounds("-258333.3334"), pounds("1.2024")), Line("AC1009-1", "cash", pounds("1"))],
            "more cash than there is": [Line("AC1009-1", "cash", pounds("-0.01")), Line("AC1009-1", "outside", pounds("0.01"))],
            "more money going out than there is": [Line("AC1009-1", "going_out", pounds("-0.01")), Line("AC1009-1", "outside", pounds("0.01"))],
        }
        before = self.book.lines()
        for name, lines in cases.items():
            with self.subTest(name), self.assertRaises(NotRight):
                self.write(lines)
        self.assertEqual(self.book.lines(), before)

    def test_when_a_later_step_fails_the_movement_is_not_there(self):
        before = self.book.lines()
        with self.assertRaises(ZeroDivisionError), self.tool.database.change() as db:
            self.book.write(db, FIRST_DAY, "Units sold", "A test", self.SOLD)
            1 / 0
        self.assertEqual(self.book.lines(), before)

    def test_the_file_itself_refuses_to_change_or_delete_a_line(self):
        for order in ("UPDATE lines SET pounds = 0", "DELETE FROM lines"):
            with self.assertRaises(sqlite3.DatabaseError), self.tool.database.change() as db:
                db.execute(order)


class DailyCheckTest(ToolTest):
    def outside_the_tool(self, order):
        """Somebody opens the file with another program."""
        with closing(sqlite3.connect(self.folder / tool_file(self))) as db, db:
            db.execute("DROP TRIGGER IF EXISTS no_change")
            db.execute("DROP TRIGGER IF EXISTS no_delete")
            db.execute(order)

    def failed(self):
        return {result["no"]: result["found"] for result in self.tool.checks.run(FIRST_DAY)["results"] if not result["passed"]}

    def test_on_the_first_day_only_the_3100_pounds_of_fw1018_do_not_fit(self):
        last = self.tool.checks.last()
        self.assertEqual(last["at"], "2027-01-04 07:30")
        self.assertEqual([result["no"] for result in last["results"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual([result["no"] for result in last["results"] if not result["passed"]], [4])
        self.assertIn("AC1018-1", last["results"][3]["found"][0])
        self.assertIn("3,100.00", last["results"][3]["found"][0])
        self.assertTrue(last["money_may_move"])

    def test_a_changed_line_is_named_and_all_approvals_stop(self):
        self.assertIsNone(self.tool.checks.stopped(FIRST_DAY))
        row = self.book.lines(account="AC1003-1")[0]["row"]
        self.outside_the_tool(f"UPDATE lines SET cause = 'Something else' WHERE row = {row}")
        self.assertEqual(list(self.failed()), [4, 5])
        self.assertIn(f"Line {row} ", self.tool.checks.last()["results"][4]["found"][0])
        self.assertEqual(self.tool.checks.stopped(FIRST_DAY), "The money book does not add up. All approvals have stopped. Payments and Compliance know.")

    def test_each_kind_of_damage_is_found(self):
        cases = {
            1: "UPDATE lines SET pounds = pounds + 1 WHERE row = 1",
            2: "UPDATE accounts SET units = units + 1 WHERE number = 'AC1005-1'",
            3: "UPDATE accounts SET cash = -1 WHERE number = 'AC1005-1'",
            5: "DELETE FROM lines WHERE movement = 5",
        }
        for no, order in cases.items():
            with self.subTest(no):
                self.setUp()
                self.outside_the_tool(order)
                self.assertIn(no, self.failed())
                self.assertTrue(self.tool.checks.stopped(FIRST_DAY))

    def test_the_last_movement_cannot_disappear_without_being_noticed(self):
        self.outside_the_tool("DELETE FROM lines WHERE movement = (SELECT MAX(movement) FROM lines)")
        self.assertIn(5, self.failed())

    def test_the_gap_stays_when_a_new_movement_follows(self):
        """Also when somebody made the accounts fit again."""
        self.outside_the_tool("DELETE FROM lines WHERE movement = (SELECT MAX(movement) FROM lines)")
        with self.tool.database.change() as db:
            self.book.write(db, FIRST_DAY, "Charge given back", "A test", [Line("AC1002-1", "charges", pounds(-1)), Line("AC1002-1", "cash", pounds(1))])
        self.assertIn(5, self.failed())

    def test_lines_at_the_end_are_gone_and_the_tool_goes_on(self):
        """At once, after a restart, and after new movements."""
        gone = "DELETE FROM lines WHERE row > (SELECT MAX(row) FROM lines) - {}"
        for case, work in {"three": [gone.format(3)], "one": [gone.format(1)], "one, and where the book ended": [gone.format(1), "DELETE FROM book_end"],
                           "one, and the whole table that remembers the end": [gone.format(1), "DROP TABLE book_end"], "everything, and where the book ended": ["DELETE FROM lines", "DELETE FROM book_end"]}.items():
            for restart in (False, True):
                if not restart and "DROP" in work[-1]:
                    continue  # the running tool stops with an error, and nothing is written
                with self.subTest(case, restart=restart):
                    self.setUp()
                    for one in work:
                        self.outside_the_tool(one)
                    for _ in range(2):
                        if restart:
                            self.open()
                        self.assertIn(5, self.failed())
                        self.assertTrue(self.tool.checks.stopped(FIRST_DAY))
                        with self.tool.database.change() as db:
                            self.book.write(db, FIRST_DAY, "Charge given back", "A test", [Line("AC1002-1", "charges", pounds(-1)), Line("AC1002-1", "cash", pounds(1))])

    def test_a_missing_price_is_named_but_does_not_stop_the_other_options(self):
        self.outside_the_tool("DELETE FROM prices WHERE day = '2027-01-04' AND option = 'Growth'")
        failed = self.failed()
        self.assertIn("Growth", failed[6][0])
        self.assertIsNone(self.tool.checks.stopped(FIRST_DAY))

    def test_the_check_runs_once_on_each_working_day_at_0730(self):
        self.tool.run(datetime(2027, 1, 5, 7, 29))
        self.assertEqual(self.tool.checks.last()["at"], "2027-01-04 07:30")
        for _ in range(2):
            self.tool.run(datetime(2027, 1, 11, 7, 30))
        self.assertEqual([check["at"] for check in self.tool.checks.all()],
                         [f"2027-01-{day:02} 07:30" for day in (4, 5, 6, 7, 8, 11)])


class PriceTest(ToolTest):
    def with_prices(self, **changed):
        """The practice file, with other prices for 5 January."""
        feed = self.tool.feed
        self.open(feed=lambda day: feed(day) | {k: v for k, v in changed.items()} if day == date(2027, 1, 5) else feed(day))
        self.tool.run(datetime(2027, 1, 5, 7, 0))
        return self.tool.prices

    def test_a_price_counts_from_0700_for_the_whole_day(self):
        self.tool.run(datetime(2027, 1, 5, 6, 59))
        with self.assertRaises(NoPrice):
            self.tool.prices.today("Steady", date(2027, 1, 5))
        self.tool.run(datetime(2027, 1, 5, 7, 0))
        self.assertEqual(self.tool.prices.today("Steady", date(2027, 1, 5)), pounds("1.2023"))

    def test_a_price_that_moved_12_percent_is_not_used(self):
        prices = self.with_prices(Growth=pounds("2.2557"))
        with self.assertRaises(NoPrice) as stop:
            prices.today("Growth", date(2027, 1, 5))
        self.assertEqual(str(stop.exception), "The price for Growth is not right today. No money moves until Payments has checked it.")
        self.assertEqual(prices.today("Steady", date(2027, 1, 5)), pounds("1.2023"))
        self.assertEqual([(row["option"], row["reason"]) for row in prices.to_check(date(2027, 1, 5))], [("Growth", "It moved by 12.0% from 2.0140 pounds.")])
        # The value stays on the last price that was right
        self.assertEqual(self.tool.value("AC1002-1", date(2027, 1, 5)).result, pounds("20140.00"))

    def test_exactly_10_percent_is_fine_and_a_little_more_is_not(self):
        self.assertEqual(self.with_prices(Growth=pounds("2.2154"), Balanced=pounds("1.6435")).today("Growth", date(2027, 1, 5)), pounds("2.2154"))
        with self.assertRaises(NoPrice):
            self.tool.prices.today("Balanced", date(2027, 1, 5))

    def test_a_missing_or_impossible_price_is_not_used(self):
        prices = self.with_prices(Growth=None, Balanced=pounds("0"))
        for option in ("Growth", "Balanced"):
            with self.subTest(option), self.assertRaises(NoPrice):
                prices.today(option, date(2027, 1, 5))
        self.assertEqual(len(prices.to_check(date(2027, 1, 5))), 2)


def tool_file(test):
    return test.tool.database.file.name


if __name__ == "__main__":
    unittest.main()
