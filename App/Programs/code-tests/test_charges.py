"""all monthly charges with one click, and the one-off charges."""
import re
import unittest
from datetime import date, datetime

from helpers import AppTest, pounds, words
from test_payments import HOLLIS, LEADER, PR02, PR11, PR15, PaymentTest

from app import charges
from app.jobs import SUGGESTION
from app.rules import VERSION
from app.ten_checks import SERVICE


class RunTest(PaymentTest):
    def setUp(self):
        super().setUp()
        self.runs = self.tool.runs

    def broken(self, run=None):
        return [check.no for check in self.runs.checks(run or self.runs.waiting()[0]) if check.problem]

    def test_x17_the_run_for_december(self):
        run, = self.runs.waiting()
        lines = {line["account"]: line["pounds"] for line in self.runs.lines(run)}
        self.assertEqual((run["month"], len(lines), sum(lines.values())), ("2026-12", 38, pounds("2456.74")))
        self.assertIn("AC1010-1", lines)
        self.assertNotIn("AC2006-1", lines)
        self.assertEqual({number: lines[f"AC{number}-1"] for number in (1001, 1003, 1004, 1005, 1017, 1030)},
                         {1001: pounds(24), 1003: pounds("37.49"), 1004: pounds("33.33"), 1005: pounds("6.75"), 1017: pounds("134.58"), 1030: pounds("183.33")})
        self.assertEqual(self.broken(), [])

    def test_the_release_takes_every_charge_and_the_book_adds_up(self):
        run, = self.runs.waiting()
        before = self.worth("AC1003-1")
        self.runs.release(run["row"], *HOLLIS)
        self.assertEqual(sum(self.book.pots("charges").values()), pounds("2456.74"))
        self.assertAlmostEqual(self.worth("AC1003-1"), before - pounds("37.49"), delta=pounds("0.01"))
        self.assertEqual((self.runs.waiting(), self.tool.charges.open("AC1003-1", self.now.date())), ([], []))
        self.assertEqual(self.tool.checks.last()["why"], "After the monthly run")
        self.book_is_right()
        movement = [line for line in self.book.lines(account="AC1003-1") if line["kind"] == "Charge for December 2026"][0]["movement"]
        self.assertEqual(self.book.why(movement)[0][1].steps[-1].result, "37.49")

    def test_x18_released_from_two_windows(self):
        run, = self.runs.waiting()
        self.runs.release(run["row"], *HOLLIS)
        lines = len(self.book.lines())
        self.refused("This was already done.", self.runs.release, run["row"], *HOLLIS)
        self.assertEqual(len(self.book.lines()), lines)

    def test_all_or_nothing(self):
        run, write, calls = self.runs.waiting()[0], self.book.write, []

        def closed_in_the_middle(*values, **more):
            calls.append(1)
            if len(calls) == 30:
                raise KeyboardInterrupt
            return write(*values, **more)
        self.book.write = closed_in_the_middle
        with self.assertRaises(KeyboardInterrupt):
            self.runs.release(run["row"], *HOLLIS)
        self.start()
        self.assertEqual(self.book.pots("charges"), {})
        self.tool.runs.release(run["row"], *HOLLIS)
        self.assertEqual(sum(self.book.pots("charges").values()), pounds("2456.74"))

    def test_only_payments_releases(self):
        run, = self.runs.waiting()
        self.refused("Only the Payments Manager", self.runs.release, run["row"], *LEADER)

    def test_x19_each_run_check_broken_in_turn(self):
        def change(order, *values):
            with self.tool.database.change() as db:
                db.execute(order, values)

        def book():
            change("DROP TRIGGER no_change")
            change("UPDATE lines SET pounds = pounds + 1 WHERE row = 5")
            self.tool.checks.run(self.now)
        ways = {1: lambda: change("UPDATE prices SET used = 0 WHERE option = 'Growth' AND day = '2027-01-04'"),
                2: lambda: change("INSERT INTO monthly_charges VALUES ('AC1003-1', '2026-12', 3749, NULL, 'payments', '2027-01-04')"),
                3: book,
                4: lambda: change("UPDATE run_lines SET pounds = pounds + 1 WHERE account = 'AC1003-1'"),
                5: lambda: setattr(self.tool.library, "problem", lambda day: "Rules need checking: document 07 is now version 7. Nothing is approved or charged until then.")}
        for no, break_it in ways.items():
            with self.subTest(no):
                self.setUp()
                break_it()
                run, = self.runs.waiting()
                self.assertEqual(self.broken(run), [no])
                self.refused("cannot be released", self.runs.release, run["row"], *HOLLIS)
                self.assertEqual(self.book.pots("charges"), {})

    def test_an_open_account_that_is_missing_or_twice(self):
        with self.tool.database.change() as db:
            db.execute("DELETE FROM run_lines WHERE account = 'AC1003-1'")
        self.assertEqual(self.broken(), [2])

    def test_x20_an_account_that_opened_in_the_month(self):
        with self.tool.database.change() as db:
            db.execute("INSERT INTO accounts (number, client_id, product, status, opened) VALUES ('AC1016-1', 'FW1016', 'Investment Account', 'Open', '2027-01-22')")
            from app.book import Line
            self.book.write(db, date(2027, 1, 29), "Money in", "Test", [Line("AC1016-1", "cash", pounds(50000)), Line("AC1016-1", "outside", pounds(-50000))])
        self.move(2027, 2, 1, 9)
        december, january = self.runs.waiting()
        self.assertEqual({line["account"]: line["pounds"] for line in self.runs.lines(january)}["AC1016-1"], pounds("5.37"))
        self.assertNotIn("AC1016-1", {line["account"] for line in self.runs.lines(december)})
        self.assertEqual(self.broken(january), [])

    def test_the_second_sum_is_really_another_one(self):
        for amount, product in ((64000, "Personal Pension"), (99999, "Stocks and Shares ISA"), (510000, "Investment Account"), (500000, "Investment Account"), ("0.01", "Investment Account")):
            for first, last in ((1, 31), (22, 31), (31, 31)):
                from app import sums
                self.assertEqual(charges.second_sum(pounds(amount), product, date(2027, 1, 29), last - first + 1, 31), sums.monthly_charge(pounds(amount), product, date(2027, 1, 29), date(2027, 1, first), date(2027, 1, last)).result)

    def test_who_takes_everything_out_leaves_the_run(self):
        self.approved(PR11)
        run, = self.runs.waiting()
        self.assertEqual((len(self.runs.lines(run)), self.broken(run)), (37, []))
        self.assertEqual([(row["account"], row["pounds"]) for row in self.runs.already_paid(run)], [("AC1005-1", pounds("6.75"))])
        self.runs.release(run["row"], *HOLLIS)
        self.book_is_right()

    def test_a_stopped_client_is_charged_like_everyone_until_the_law_freezes_the_money(self):
        run, = self.runs.waiting()
        self.assertIn("AC1010-1", [line["account"] for line in self.runs.lines(run)])
        self.tool.stops.set("FW1010", "mlro", payments=True, charges=True)
        self.assertIn("AC1010-1", [line["account"] for line in self.runs.lines(run)])
        self.assertEqual(self.broken(run), [])
        self.runs.release(run["row"], *HOLLIS)
        self.assertNotIn("AC1010-1", self.book.pots("charges"))

    def test_chg07_what_is_unusual(self):
        self.assertEqual(self.runs.unusual(self.runs.waiting()[0]), [])
        with self.tool.database.change() as db:
            from app.book import Line
            self.book.write(db, date(2027, 1, 20), "Money in", "Test", [Line("AC1005-1", "cash", pounds(30000)), Line("AC1005-1", "outside", pounds(-30000))])
        self.move(2027, 2, 1, 9)
        unusual = self.runs.unusual(self.runs.waiting()[1])
        self.assertEqual([row["account"] for row in unusual], ["AC1005-1"])
        self.assertIn("30,000.00 pounds came in", unusual[0]["reason"])

    def test_a_run_with_a_wrong_rule_is_thrown_away_and_made_again(self):
        run, = self.runs.waiting()
        self.runs.throw_away(run["row"], *HOLLIS)
        self.assertEqual(self.runs.waiting(), [])
        self.tool.run()
        self.assertEqual(self.runs.waiting(), [])
        self.runs.make_again("2026-12", *HOLLIS)
        self.assertEqual(sum(line["pounds"] for line in self.runs.lines(self.runs.waiting()[0])), pounds("2456.74"))


class ListOfSuggestionsTest(PaymentTest):
    def test_rec04_one_line_for_the_run(self):
        self.seconds = 1000
        self.tool.looks.seconds = lambda: self.seconds
        run, = self.tool.runs.waiting()
        self.tool.looks.opened(f"Run {run['row']}", "payments")
        self.seconds += 25
        self.tool.runs.release(run["row"], *HOLLIS)
        line, = self.tool.jobs.lines(kind=SUGGESTION)
        self.assertEqual((line["number"], line["job"], line["made_by"], line["model"], line["rules_version"]), (1, "ADM-3", "Fixed rule", None, VERSION))
        self.assertEqual(list(line["lines"]), ["Tool and model", "When", "About which item", "What it suggested", "From which words or rule", "What the person decided", "Who, and after how many seconds"])
        self.assertEqual((line["lines"]["What the person decided"], line["lines"]["Who, and after how many seconds"]), ("Taken", "payments, 25 seconds after opening the item"))
        self.assertIn("2,456.74", line["lines"]["What it suggested"])

    def test_the_numbers_have_no_gap_and_a_line_cannot_be_changed(self):
        run, = self.tool.runs.waiting()
        self.tool.runs.throw_away(run["row"], *HOLLIS)
        self.tool.switches.stop(*HOLLIS)
        self.tool.runs.make_again("2026-12", *HOLLIS)
        with self.assertRaises(KeyboardInterrupt), self.tool.database.change() as db:
            self.tool.jobs.switch(db, "x", "off", "payments", None)
            raise KeyboardInterrupt
        self.tool.runs.release(self.tool.runs.waiting()[0]["row"], *HOLLIS)
        self.assertEqual([(line["number"], line["kind"], line["job"]) for line in self.tool.jobs.lines()], [(1, "Suggestion", "ADM-3"), (2, "Switch", None), (3, "Suggestion", "ADM-3")])
        self.assertEqual(self.tool.jobs.lines()[0]["lines"]["What the person decided"], "Not used")
        for order in ("UPDATE job_lines SET job = 'x'", "DELETE FROM job_lines"):
            with self.assertRaises(Exception), self.tool.database.change() as db:
                db.execute(order)

    def test_aut04_the_one_place_that_is_asked(self):
        self.tool.jobs.may_work = lambda job: job != "ADM-3"
        self.move(2027, 2, 1, 9)
        self.assertEqual([run["month"] for run in self.tool.runs.waiting()], ["2026-12"])
        with self.tool.database.change() as db:
            self.tool.other_charges.prepare(db, "Paper statements", "AC1002-1", "service", "Asked by phone")
        self.assertEqual(self.tool.other_charges.waiting(), [])
        del self.tool.jobs.may_work
        self.tool.run()
        self.assertEqual([run["month"] for run in self.tool.runs.waiting()], ["2026-12", "2027-01"])

    def test_no_line_about_a_stop(self):
        self.tool.stops.set("FW1010", "mlro", payments=True, charges=False)
        self.assertEqual(self.tool.jobs.lines(), [])


class OtherChargesTest(PaymentTest):
    def setUp(self):
        super().setUp()
        self.other = self.tool.other_charges

    def test_x13_the_same_day_charge(self):
        number, payment = self.approved(PR15)
        self.assertEqual(self.book.pots("charges"), {})
        self.payments.sent(payment, "payments")
        self.assertEqual(self.book.pots("charges"), {"AC1021-1": pounds(25)})
        self.book_is_right()
        self.payments.came_back(payment, "payments")
        self.assertEqual(self.book.pots("charges"), {"AC1021-1": pounds(25)})

    def test_x13_not_when_it_was_sent_a_day_later(self):
        number, payment = self.approved(PR15)
        self.move(2027, 1, 5, 9)
        self.payments.sent(payment, "payments")
        self.assertEqual(self.book.pots("charges"), {})

    def test_the_same_day_charge_must_fit_too(self):
        worth, december = self.worth("AC1021-1"), self.tool.charges.open("AC1021-1", self.now.date())[0].sum.result
        fits = self.enter(PR15, amount=worth - december - 25)
        self.assertNotEqual(self.stage(fits), SERVICE)
        self.requests.set_amount(fits, "service", worth - december - pounds("24.99"))
        self.assertEqual(self.stage(fits), SERVICE)

    def test_everything_on_the_same_day_needs_a_person(self):
        self.assertEqual(self.stage(self.enter(PR11, same_day=True)), SERVICE)

    def test_paper_statements_wait_for_the_click(self):
        self.other.paper_statements("AC1002-1", "service", "Asked by phone on 4 January")
        charge, = self.other.waiting()
        self.assertEqual((charge["pounds"], charge["kind"]), (pounds(10), "Paper statements"))
        self.assertEqual(self.book.pots("charges"), {})
        self.refused("Only the Payments Manager", self.other.release, charge["row"], *LEADER)
        self.other.release(charge["row"], *HOLLIS)
        self.assertEqual(self.book.pots("charges"), {"AC1002-1": pounds(10)})
        self.refused("This was already done.", self.other.release, charge["row"], *HOLLIS)
        self.refused("already", self.other.paper_statements, "AC1002-1", "service", "Again")
        self.assertEqual(self.tool.jobs.lines()[-1]["lines"]["What the person decided"], "Taken")
        self.book_is_right()

    def test_chg06_never_for_a_client_who_needs_paper(self):
        """FW2002 has a support note for large print that Client Care has not confirmed yet, and has paid 10 pounds in December."""
        self.refused("Client Care has not confirmed", self.other.paper_statements, "AC2002-1", "service", "Asked by phone")
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE support_notes SET confirmed = 1")
        self.refused("free for this client", self.other.paper_statements, "AC2002-1", "service", "Asked by phone")
        self.assertEqual(self.other.waiting(), [])

    def test_once_a_year_also_with_the_old_records(self):
        self.refused("1 December 2026", self.other.paper_statements, "AC1021-1", "service", "Asked by phone")

    def test_a_copy_of_an_old_statement(self):
        self.refused("free", self.other.old_statement, "AC1002-1", "service", date(2021, 1, 5), "Asked by phone")
        self.other.old_statement("AC1002-1", "service", date(2021, 1, 3), "Asked by phone")
        self.assertEqual(self.other.waiting()[0]["pounds"], pounds(5))
        self.other.refuse(self.other.waiting()[0]["row"], *HOLLIS)
        self.assertEqual((self.other.waiting(), self.tool.jobs.lines()[-1]["lines"]["What the person decided"]), ([], "Not used"))

    def test_a_request_behind_every_charge(self):
        self.refused("Write how the client asked", self.other.paper_statements, "AC1002-1", "service", " ")

    def test_a_waiting_charge_is_taken_when_everything_goes(self):
        self.other.old_statement("AC1005-1", "service", date(2020, 1, 3), "Asked by phone")
        _, payment = self.approved(PR11)
        self.assertEqual(self.other.waiting(), [])
        self.assertEqual(self.payments.one(payment)["for_client"], pounds("18113.38"))
        self.book_is_right()


class ChargePagesTest(AppTest):
    def test_the_page_and_the_click(self):
        payments = self.sign_in("payments")
        self.assertIn("The charges for December 2026 are ready to release 38 accounts, 2,456.74 pounds", words(payments.get("/")))
        page = payments.get("/charges")
        for text in ("2,456.74", "Margaret Tilbrook", "37.49", "A second, separate sum gives the same amount for each account", "Why?"):
            self.assertIn(text, words(page))
        address = re.search(r'action="(/charges/runs/\d+/release)"', page.text)[1]
        self.assertEqual(payments.post(address).status_code, 200)
        self.assertEqual(payments.post(address).status_code, 409)
        self.assertIn("This was already done.", words(payments.post(address)))
        self.assertIn("Charge for December 2026, 37.49 pounds", words(self.sign_in("service").get("/accounts/AC1003-1")))
        self.assertNotIn("ready to release", words(payments.get("/")))

    def test_release_is_switched_off_with_the_reason(self):
        with self.tool.database.change() as db:
            db.execute("UPDATE prices SET used = 0 WHERE option = 'Growth' AND day = '2027-01-04'")
        page = self.sign_in("payments").get("/charges")
        self.assertRegex(page.text, r"<button[^>]* disabled")
        self.assertIn("The price for Growth is not right today.", words(page))

    def test_the_others_can_read_but_not_click(self):
        for name in ("service", "teamleader", "headservice", "headcompliance", "handler1"):
            browser = self.sign_in(name)
            page = browser.get("/charges")
            self.assertIn("2,456.74", words(page), name)
            self.assertNotIn("<button", page.text.split("<main")[1], name)
            self.assertEqual(browser.post("/charges/runs/1/release").status_code, 404, name)
        self.assertEqual(self.sign_in("dpo").get("/charges").status_code, 404)
        self.assertEqual(self.sign_in("marketing").get("/charges").status_code, 403)

    def test_customer_services_notes_paper_statements(self):
        service = self.sign_in("service")
        self.assertIn("/accounts/AC1002-1/service", service.get("/accounts/AC1002-1").text)
        service.post("/accounts/AC1002-1/service", data={"kind": "Paper statements", "asked": "By phone on 4 January"})
        payments = self.sign_in("payments")
        self.assertIn("By phone on 4 January", words(payments.get("/charges")))
        self.assertIn("1 one-off charge", words(payments.get("/")))
        payments.post("/charges/other/1/release")
        self.assertIn("Paper statements, 10.00 pounds", words(service.get("/accounts/AC1002-1")))
        self.assertEqual(self.sign_in("handler1").post("/accounts/AC1002-1/service", data={"kind": "Paper statements", "asked": "x"}).status_code, 404)

    def test_the_job_is_switched_off(self):
        self.tool.jobs.may_work = lambda job: job != "ADM-3"
        self.assertIn("This job is switched off", words(self.sign_in("payments").get("/charges")))

    def test_same_day_words(self):
        self.now = datetime(2027, 1, 4, 11)
        number = self.tool.requests.enter("service", **PR15)
        self.assertIn("25.00 pounds more", words(self.sign_in("service").get(f"/requests/{number}")))
        self.tool.requests.enter("service", **PR02)


if __name__ == "__main__":
    unittest.main()
