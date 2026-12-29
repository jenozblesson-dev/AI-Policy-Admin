"""a request is checked with 10 fixed rules, and a new bank account is safe to use."""
import unittest
from datetime import date, datetime

from helpers import FIRST_DAY, PROJECT, ToolTest, pounds

from app.rules import rule
from app import practice, ten_checks
from app.bank import NotPossible
from app.ten_checks import HOLD, READY, SERVICE, WAITING

GOOD = {"client_id": "FW2001", "asker": "Priya Nambiar", "words": "2500 from the ISA", "amount": pounds(2500), "identity_passed": True}
PENSION = {"client_id": "FW1009", "asker": "Alastair Penhallow", "words": "10k", "amount": pounds(10000), "identity_passed": True, "wise": True, "tax_told": True, "other_pension": "No"}
NEW_ACCOUNT = ("Priya Nambiar", "ZZ-00-07", "20481516")


class RequestTest(ToolTest):
    def setUp(self):
        super().setUp()
        self.now = FIRST_DAY
        self.open(clock=lambda: self.now)
        self.requests = self.tool.requests

    def enter(self, start=GOOD, who="service", **more):
        return self.requests.enter(who, **(start | more))

    def failed(self, number):
        """The numbers of the checks that did not pass, and their reasons."""
        return {check.no: check.reason for check in self.requests.checks(self.requests.one(number)) if check.state == ten_checks.FAILED}

    def stage(self, number):
        return self.requests.stage(self.requests.one(number))

    def crm(self, order, *values):
        with self.tool.crm.database.change() as db:
            db.execute(order, values)


class TenChecksTest(RequestTest):
    def test_all_30_practice_requests_give_the_right_result(self):
        rows = practice.run_requests()
        self.assertEqual(len(rows), 30)
        self.assertEqual([(row["item"], row["expected"], row["actual"], row["reason"]) for row in rows if not row["passed"]], [])

    def test_the_counts_as_agreed(self):
        results = [row["Right result"] for row in practice._rows("Requests", "practice-requests.xlsx")]
        self.assertEqual([results.count(result) for result in (READY, WAITING, HOLD, SERVICE)], [8, 1, 1, 20])

    def test_a_request_that_comes_after_others(self):
        """The file says it, and no ID stands in the code. Without the earlier one, PR-28 asks for its amount for the first time."""
        rows = practice._rows("Requests", "practice-requests.xlsx")
        last = next(row for row in rows if row["Comes after"])
        self.assertEqual([row["ID"] for row in practice.comes_after(last, rows)], ["PR-02"])
        chain = [{"ID": "A", "Comes after": None}, {"ID": "B", "Comes after": "A"}, {"ID": "C", "Comes after": "B"}]
        self.assertEqual([row["ID"] for row in practice.comes_after(chain[2], chain)], ["A", "B"])
        with practice.started() as start:
            self.assertFalse(practice.mark_request(start, last | {"Comes after": None}, rows)["passed"])
        self.assertNotRegex((PROJECT / "app" / "practice.py").read_text(encoding="utf-8").split("def run_requests")[1], r"PR-\d")

    def test_x6_each_check_broken_in_turn(self):
        self.assertEqual((self.failed(self.enter(PENSION)), self.stage("W022")), ({}, READY))
        broken = {
            1: lambda: self.enter(PENSION, differs="My new address is 9 Elm Terrace", amount=pounds(9001)),
            2: lambda: self.enter(PENSION, identity_passed=False, amount=pounds(9002)),
            3: lambda: self.enter(PENSION, asker="Somebody Else", amount=pounds(9003)),
            4: lambda: self.enter(PENSION, amount=pounds("310620.01")),
            5: lambda: self.enter(PENSION, amount=pounds(9005), new_bank_account=("Alastair Penhallow", "ZZ-00-07", "20481516")),
            6: lambda: self.enter(PENSION, amount=pounds(9006), tax_told=False),
            9: lambda: self.enter(PENSION, amount=pounds(9009), warning="the man on the phone says I must"),
            10: lambda: self.enter(PENSION),
        }
        for no, enter in broken.items():
            with self.subTest(no):
                self.assertEqual(list(self.failed(enter())), [no])
        self.assertEqual(list(self.failed(self.enter(client_id="FW1028", asker="Neil Quillon", amount=pounds(5000)))), [7])
        with self.tool.database.change() as db:
            db.execute("INSERT INTO stops VALUES ('FW1009', 1, 0, 'mlro', '2027-01-04')")
        number = self.enter(PENSION, amount=pounds(9008))
        self.assertEqual((self.failed(number), self.stage(number)), ({8: "On hold. Reason not shown."}, HOLD))

    def test_the_messages_as_agreed(self):
        self.assertEqual(self.failed(self.enter(client_id="FW1011", asker="Celeste Vautrin", amount=pounds(25000)))[4], "The amount is more than the account is worth today (20,140.00).")
        self.assertIn("The earliest age for taking money from a pension is 55 (document 05).", self.failed(self.enter(PENSION, client_id="FW1007", asker="Victor Dresen", amount=pounds(5000)))[6])

    def test_the_open_charge_and_other_requests_count_too(self):
        """FW2001 has 31,374.00 pounds and an open charge of 11.81."""
        self.assertEqual(self.failed(self.enter(amount=pounds("31362.19"))), {})
        self.assertIn("other requests (31,362.19)", self.failed(self.enter(amount=pounds("0.01")))[4])
        self.setUp()
        self.assertIn("charges that are still open (11.81)", self.failed(self.enter(amount=pounds("31362.20")))[4])

    def test_b8_an_earlier_request_for_everything_promises_the_whole_value(self):
        self.enter(amount=None, everything=True)
        number = self.enter(amount=pounds(1))
        self.assertIn("other requests (31,374.00)", self.failed(number)[4])

    def test_many_open_requests_of_one_account_stay_quick(self):
        """Each earlier request is worked out once, and not again for each later one."""
        for more in range(9):
            number = self.enter(amount=pounds(10 + more))
        calls, value = [], self.tool.value
        self.tool.value = lambda *of: calls.append(1) or value(*of)
        self.failed(number)
        self.assertLess(len(calls), 60)

    def test_b10_this_months_charge_counts_from_the_value_less_the_open_charges(self):
        total, still_open, this_month = self.tool.charges.everything("AC1006-1", FIRST_DAY.date())
        self.assertEqual((this_month.sum.result, total.result), (pounds("8.82"), pounds("240402.85")))

    def test_zero_and_less_are_not_amounts(self):
        for amount in ("0", "-5"):
            self.assertIn(4, self.failed(self.enter(amount=pounds(amount))))
        with self.assertRaises(NotPossible):
            self.enter(amount=pounds("1.005"))

    def test_exactly_one_client_must_fit(self):
        number = self.enter(client_id=None, client_words="Grace Hollinshead", asker="Grace Hollinshead")
        self.assertIn("FW1014 (Grace Hollinshead) or FW1015 (Grace M Hollinshead)", self.failed(number)[1])
        self.requests.choose_client(number, "service", "FW1015")
        self.assertNotIn(1, self.failed(number))
        for words, client in {"harriet colwell": "FW1001", "FW1018": "FW1018", "Tom Fairclough": "FW1018", "Judith Amberley": "FW1031", "nobody": None}.items():
            self.assertEqual(self.requests.one(self.enter(client_id=None, client_words=words, amount=pounds(1)))["client_id"], client, words)

    def test_a_client_without_an_account(self):
        self.assertEqual(self.failed(self.enter(client_id="FW1016", asker="Rowan Ackerley"))[1], "This client has no account.")
        self.assertIn("not open", self.failed(self.enter(PENSION, client_id="FW2006", asker="Osian Treharne"))[1])

    def test_an_email_needs_a_call_to_the_number_that_we_hold(self):
        number = self.enter(client_id="FW1002", asker="Daniel Oduya", how="email", sender="daniel.oduya@mail.example", amount=pounds(1000))
        self.assertIn("07700 900102", self.failed(number)[2])
        self.requests.confirm_identity(number, "service")
        self.assertEqual(self.stage(number), READY)

    def test_who_may_ask_and_who_must_agree(self):
        cases = [("FW1022", "Priti Sandhar", False, []), ("FW1022", "Marcus Tidewell", True, []), ("FW1026", "Walter Ellerby", False, []),
                 ("FW1026", "Isla Ellerby", False, []), ("FW1026", "Joan Ellerby", True, ["Philip Marsh"]), ("FW1018", "Tom Fairclough", True, ["Nadia Fairclough"])]
        for client, asker, may, others in cases:
            with self.subTest(asker):
                number = self.enter(client_id=client, asker=asker, amount=pounds(100))
                for person in others:
                    self.assertIn(person, self.failed(number)[3])
                    self.requests.agree(number, "service", person)
                self.assertEqual(3 not in self.failed(number), may)

    def test_x46_an_agreement_counts_for_one_amount_and_one_bank_account(self):
        number = self.enter(client_id="FW1018", asker="Tom Fairclough", amount=pounds(100))
        self.requests.agree(number, "service", "Nadia Fairclough")
        self.assertEqual(self.failed(number), {})
        self.requests.set_amount(number, "service", pounds(200))
        self.assertIn("Nadia Fairclough must also agree.", self.failed(number)[3])
        self.assertEqual(self.requests.agreements(self.requests.one(number)), [])
        self.requests.agree(number, "service", "Nadia Fairclough")
        self.assertEqual(self.failed(number), {})
        self.requests.set_new_bank_account(number, "service", "Tom Fairclough", "ZZ-00-07", "20481516")
        self.requests.call_back(number, "service", "1516")
        self.assertIn("Nadia Fairclough must also agree.", self.failed(number)[3])
        self.requests.set_amount(number, "service", None, everything=True)
        self.requests.agree(number, "service", "Nadia Fairclough")
        self.assertEqual(self.failed(number), {})

    def test_nobody_can_agree_before_the_amount_and_the_bank_account_are_known(self):
        for missing in ({"amount": None}, {"new_bank_account": ("", "", "")}):
            number = self.enter(**({"client_id": "FW1018", "asker": "Tom Fairclough", "amount": pounds(100)} | missing))
            with self.assertRaisesRegex(NotPossible, "amount and the bank account"):
                self.requests.agree(number, "service", "Nadia Fairclough")

    def test_only_a_confirmed_permission_counts(self):
        self.crm("INSERT INTO permissions (client_id, full_name, kind, confirmed) VALUES ('FW2001', 'Ravi Nambiar', 'Power of attorney', 0)")
        number = self.enter(asker="Ravi Nambiar")
        self.assertEqual(list(self.failed(number)), [3, 9])
        self.crm("UPDATE permissions SET confirmed = 1")
        self.assertEqual(self.failed(number), {})

    def test_pension_wise_is_only_asked_before_the_first_withdrawal(self):
        self.assertIn("Pension Wise", self.failed(self.enter(PENSION, wise=False))[6])
        self.assertEqual(self.failed(self.enter(PENSION, client_id="FW2002", asker="Leonard Ashcombe", wise=False, amount=pounds(1500))), {})

    def test_x14_someone_who_turns_55_tomorrow(self):
        self.crm("UPDATE people SET date_of_birth = '1972-01-05' WHERE client_id = 'FW1009'")
        number = self.enter(PENSION)
        self.assertIn("55", self.failed(number)[6])
        self.now = datetime(2027, 1, 5, 10)
        self.assertEqual(self.failed(number), {})
        self.assertEqual([rule("earliest_pension_age", day) for day in (date(2028, 4, 5), date(2028, 4, 6))], [55, 57])

    def test_x15_what_does_not_fit_the_simple_tax_rule(self):
        """FW1001 took money on 16 December 2026. The same tax month ends on 5 January."""
        number = self.enter(PENSION, client_id="FW1001", asker="Harriet Colwell", amount=pounds(1000))
        self.assertIn("second withdrawal in the same tax month", self.failed(number)[6])
        self.now = datetime(2027, 1, 6, 10)
        self.assertEqual(self.failed(number), {})
        with self.tool.database.change() as db:
            db.execute("UPDATE pensions SET tax_code = 'K475' WHERE account = 'AC1009-1'")
        self.assertIn("K475", self.failed(self.enter(PENSION))[6])
        self.assertIn("tax-free money from another pension", self.failed(self.enter(PENSION, client_id="FW1003", asker="Margaret Tilbrook", other_pension="Yes"))[6])

    def test_x16_a_tax_year_without_numbers(self):
        number = self.enter(PENSION)
        self.now = datetime(2027, 4, 6, 10)
        self.assertIn("Rules need checking", self.failed(number)[6])

    def test_same_amount_within_5_working_days(self):
        self.enter()
        self.now = datetime(2027, 1, 11, 10)
        number = self.enter()
        self.assertIn("W022", self.failed(number)[10])
        self.requests.change(number, "service", "A second one", second_one_by="service")
        self.assertEqual(self.failed(number), {})
        self.now = datetime(2027, 1, 19, 10)
        self.assertEqual(self.failed(self.enter()), {})

    def test_same_day_is_not_possible_after_13(self):
        for now, possible in ((datetime(2027, 1, 4, 12, 59), True), (datetime(2027, 1, 4, 13, 0), False)):
            self.now = now
            number = self.enter(same_day=True, amount=pounds(now.hour))
            self.assertEqual("Same-day" not in self.failed(number), possible)

    def test_the_two_old_requests_were_taken_over(self):
        self.assertEqual([(row["number"], row["amount"]) for row in self.requests.all()], [("W014", 15000), ("W020", 30000)])
        self.assertEqual(self.stage("W014"), HOLD)
        self.assertEqual(self.failed("W020"), {})
        self.assertEqual(self.requests.days_late(self.requests.one("W020"), FIRST_DAY.date()), 7)
        self.assertEqual(self.requests.due(self.requests.one("W020")).result, date(2026, 12, 21))


class NewBankAccountTest(RequestTest):
    def new_account(self, **more):
        return self.enter(new_bank_account=NEW_ACCOUNT, **more)

    def test_a_call_back_and_3_working_days(self):
        number = self.new_account()
        self.assertIn("Call the client back on the number that we hold", self.failed(number)[5])
        self.requests.call_back(number, "service", "1516")
        bank = self.requests.bank_of(self.requests.one(number))
        self.assertEqual((bank["state"], bank["usable_from"], bank["called_by"]), ("Waiting before the first payment", "2027-01-07", "service"))
        self.assertEqual(self.stage(number), READY)
        self.assertEqual(self.requests.due(self.requests.one(number)).result, date(2027, 1, 12))
        self.now = datetime(2027, 1, 7, 8)
        self.assertEqual(self.requests.bank_of(self.requests.one(number))["state"], "Confirmed")

    def test_the_wrong_digits_confirm_nothing(self):
        number = self.new_account()
        with self.assertRaises(NotPossible):
            self.requests.call_back(number, "service", "1517")
        self.assertIn(5, self.failed(number))

    def test_the_second_window_finds_it_already_done(self):
        number = self.new_account()
        self.requests.call_back(number, "service", "1516")
        with self.assertRaisesRegex(NotPossible, "already done"):
            self.requests.call_back(number, "newjoiner", "1516")

    def test_after_a_new_phone_number_only_the_team_leader_can_call(self):
        self.crm("UPDATE clients SET phone_changed_on = '2026-12-20' WHERE client_id = 'FW2001'")
        number = self.new_account()
        with self.assertRaisesRegex(NotPossible, "20 December 2026.*Only the team leader"):
            self.requests.call_back(number, "service", "1516")
        self.requests.call_back(number, "teamleader", "1516", team_leader=True)
        self.crm("UPDATE clients SET phone_changed_on = '2026-12-04' WHERE client_id = 'FW2001'")
        self.requests.call_back(self.new_account(amount=pounds(7)), "service", "1516")

    def test_an_account_of_somebody_else_is_refused_and_is_a_warning_sign(self):
        number = self.enter(new_bank_account=("Ravi Nambiar", "ZZ-00-07", "20481516"))
        self.assertEqual(list(self.failed(number)), [5, 9])
        with self.assertRaises(NotPossible):
            self.requests.call_back(number, "service", "1516")

    def test_which_names_are_the_clients_own(self):
        from app.names import is_own
        cases = {"FW1009": (["Alastair Penhallow", "Sir Alastair Penhallow", "ALASTAIR PENHALLOW"], ["A Penhallow", "Alistair Penhallow"]),
                 "FW1018": (["Nadia Fairclough", "Tom Fairclough", "Nadia and Tom Fairclough", "Tom & Nadia Fairclough", "Nadia Fairclough & Tom Fairclough"], ["Fairclough", "Sam Fairclough"]),
                 "FW2005": (["Copperbeck Garden Centre Ltd", "Copperbeck Garden Centre Limited"], ["Delphine Copperbeck"]), "FW1026": (["The Ellerby Family Trust"], ["Joan Ellerby"]),
                 "FW1005": (["Jessica Marlowe", "J. Marlowe"], ["Jack Marlowe"])}
        for client_id, (own, other) in cases.items():
            client, people = self.tool.crm.client(client_id), self.tool.crm.people(client_id)
            for name in own + other:
                self.assertEqual(is_own(name, client, people), name in own, name)

    def test_b9_a_name_with_initials_is_decided_by_the_person_who_calls(self):
        from app.names import may_be_own
        cases = {"FW1009": (["A Penhallow", "Mr A. Penhallow"], ["Alistair Penhallow", "B Penhallow", "Penhallow", "A Penhalow"]),
                 "FW1015": (["Grace Hollinshead", "G Hollinshead", "G M Hollinshead"], ["Mary Hollinshead", "M Hollinshead"]),
                 "FW1018": (["T Fairclough", "T & N Fairclough"], ["S Fairclough"]), "FW2005": ([], ["C G C Ltd"])}
        for client_id, (maybe, other) in cases.items():
            client, people = self.tool.crm.client(client_id), self.tool.crm.people(client_id)
            for name in maybe + other:
                self.assertEqual(may_be_own(name, client, people), name in maybe, name)
        number = self.enter(PENSION, new_bank_account=("A Penhallow", "ZZ-00-07", "20481516"))
        self.assertEqual(list(self.failed(number)), [5])
        with self.assertRaisesRegex(NotPossible, "full name"):
            self.requests.call_back(number, "service", "1516")
        self.requests.call_back(number, "service", "1516", full_name_fits=True)
        self.assertEqual(self.failed(number), {})

    def test_b9_the_person_who_calls_can_say_that_it_is_somebody_else(self):
        number = self.enter(PENSION, new_bank_account=("A Penhallow", "ZZ-00-07", "20481516"))
        self.requests.not_the_clients_name(number, "service")
        self.assertEqual(list(self.failed(number)), [5, 9])

    def test_only_practice_sort_codes(self):
        for sort_code, number in (("12-34-56", "20481516"), ("ZZ-1-2", "20481516"), ("ZZ-00-07", "2048")):
            before = len(self.requests.all())
            with self.assertRaises(NotPossible):
                self.enter(new_bank_account=("Priya Nambiar", sort_code, number))
            self.assertEqual(len(self.requests.all()), before)

    def test_the_full_number_is_only_in_its_own_field(self):
        number = self.new_account(words="to Priya Nambiar ZZ-00-07 20481516, or 2048 1516. My phone is 07700 900135")
        self.assertEqual(self.requests.one(number)["words"], "to Priya Nambiar ZZ-00-07 (account ending 1516), or (account ending 1516). My phone is 07700 900135")
        self.requests.call_back(number, "service", "1516")
        for table in ("requests", "record"):
            self.assertNotIn("20481516", str(self.tool.database.rows(f"SELECT * FROM {table}")))


if __name__ == "__main__":
    unittest.main()
