"""One file for each client, for the client portal: the accounts, movements, requests and the last digits of the bank account."""
import json
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from helpers import pounds
from test_new_clients import DoorTest
from test_payments import LEADER, PR02, PR05, PR11, PR12, PaymentTest

from app import main, portal_files
from app.stand_in import NoAnswer

FIELDS = {"format", "client", "made_at", "accounts", "movements", "requests", "bank", "pension", "checking"}


class FilesTest(PaymentTest):
    def files(self):
        return self.tool.portal_files.all()

    def file(self, client):
        return self.files()[client]

    def request_of(self, client, number):
        return next(one for one in self.file(client)["requests"] if one["number"] == number)


class ContentTest(FilesTest):
    def test_each_client_with_an_account_has_one_file_with_the_agreed_fields(self):
        files = self.files()
        self.assertEqual(set(files), {row["client_id"] for row in self.book.accounts()})
        for client, file in files.items():
            self.assertEqual((set(file), file["format"], file["client"], file["made_at"]), (FIELDS, 1, client, "2027-01-04T10:00"))

    def test_the_account_of_a_pension_client(self):
        file = self.file("FW1001")
        self.assertEqual(file["accounts"], [{"account": "AC1001-1", "product": "Personal Pension", "option": "Steady", "opened": "2019-03-11", "units": "53333.3333", "price": "1.2024", "price_day": "2027-01-04",
                                             "invested": "64128.00", "cash": "0.00", "total": "64128.00", "values": [{"day": "2026-12-31", "total": "64000.00"}]}])
        self.assertEqual(file["movements"], [{"day": "2026-12-16", "kind": "Withdrawal", "account": "AC1001-1", "amount": "-2000.00", "request": "W019"},
                                             {"day": "2026-12-14", "kind": "Charge: same-day payment", "account": "AC1001-1", "amount": "-25.00", "request": None}])
        self.assertEqual(file["requests"], [{"number": "W019", "account": "AC1001-1", "asked": "2000.00", "asked_on": "2026-12-14", "same_day": True, "step": "Paid", "aim": "2026-12-30",
                                             "paid_on": "2026-12-16", "paid": "2000.00", "tax": None, "late": False, "needed": []}])
        self.assertEqual(file["bank"], {"name": "Harriet Colwell", "last4": "0000"})
        self.assertEqual(file["pension"], {"old_enough": True, "can_take_from": "2026-08-23", "first_money_taken_on": "2026-12-16"})
        self.assertEqual(file["checking"], [])

    def test_from_which_day_a_pension_can_be_taken(self):
        """The age is 55, and 57 from 6 April 2028."""
        for client, day in (("FW1014", "2035-04-25"), ("FW1007", "2046-11-27")):
            self.assertEqual(self.file(client)["pension"], {"old_enough": False, "can_take_from": day, "first_money_taken_on": None})
        self.assertIsNone(self.file("FW1002")["pension"])
        for born, day in (("1973-04-05", "2028-04-05"), ("1973-04-06", "2030-04-06"), ("1972-02-29", "2027-03-01")):
            self.assertEqual(portal_files.can_take_from(date.fromisoformat(born)), date.fromisoformat(day))

    def test_cash_that_is_not_invested_stands_alone(self):
        account, = self.file("FW1018")["accounts"]
        self.assertEqual((account["invested"], account["cash"], account["total"]), ("119520.00", "3100.00", "122620.00"))

    def test_money_that_waits_with_us_is_cash_until_its_payment_is_approved(self):
        def money():
            account, = self.file("FW1018")["accounts"]
            return account["cash"], account["total"]
        self.tool.mistakes.look()
        number = next(row["number"] for row in self.tool.mistakes.all() if row["account"] == "AC1018-1")
        self.tool.mistakes.say_yes(number, "service")
        self.assertEqual(money(), ("3100.00", "122620.00"))
        payment = self.approvals.approve("W022", *LEADER)
        self.assertEqual(money(), ("0.00", "119520.00"))
        self.payments.came_back(payment, "payments")
        self.assertEqual(money(), ("3100.00", "122620.00"))

    def test_money_in_and_a_transfer_have_no_minus(self):
        self.assertEqual(self.file("FW1014")["movements"], [{"day": "2026-03-26", "kind": "Transfer in", "account": "AC1014-1", "amount": "23500.00", "request": None}])
        self.assertEqual(self.file("FW2006")["movements"][0]["amount"], "-48000.00")

    def test_an_old_request_that_is_late(self):
        for client, number, aim in (("FW1010", "W014", "2026-12-08"), ("FW2003", "W020", "2026-12-21")):
            found = self.request_of(client, number)
            self.assertEqual((found["step"], found["aim"], found["late"], found["paid_on"], found["paid"], found["tax"]), ("Being checked", aim, True, None, None, None))

    def test_the_way_of_a_request_with_tax(self):
        number, payment = self.approved(PR05)
        self.assertEqual(self.request_of("FW1009", number), {"number": number, "account": "AC1009-1", "asked": "10000.00", "asked_on": "2027-01-04", "same_day": False, "step": "Approved", "aim": "2027-01-18",
                                                             "paid_on": None, "paid": None, "tax": None, "late": False, "needed": []})
        self.payments.sent(payment, "payments")
        found = self.file("FW1009")
        self.assertEqual({name: found["requests"][0][name] for name in ("step", "paid_on", "paid", "tax")}, {"step": "Paid", "paid_on": "2027-01-04", "paid": "8047.33", "tax": "1952.67"})
        self.assertEqual({(line["kind"], line["amount"], line["request"]) for line in found["movements"]}, {("Withdrawal", "-8047.33", number), ("Tax for HMRC", "-1952.67", number)})
        self.assertEqual(found["pension"]["first_money_taken_on"], "2027-01-04")
        self.payments.came_back(payment, "payments")
        found = self.file("FW1009")
        self.assertEqual({name: found["requests"][0][name] for name in ("step", "paid_on", "paid", "tax", "late")}, {"step": "Came back", "paid_on": None, "paid": None, "tax": None, "late": False})
        self.assertIn(("Withdrawal returned", "8047.33", number), {(line["kind"], line["amount"], line["request"]) for line in found["movements"]})
        self.assertIsNone(found["bank"])

    def test_everything_shows_what_is_left_after_the_charges_and_the_closed_account_goes(self):
        number, payment = self.enter(PR11), None
        self.assertEqual(self.request_of("FW1005", number)["asked"], "18118.38")
        payment = self.approvals.approve(number, *LEADER)
        self.payments.sent(payment, "payments")
        found = self.file("FW1005")
        self.assertEqual((found["accounts"], found["requests"][0]["asked"], found["requests"][0]["step"]), ([], "18118.38", "Paid"))
        self.assertIn({"day": "2027-01-04", "kind": "Withdrawal", "account": "AC1005-1", "amount": "-18118.38", "request": number}, found["movements"])
        self.assertIn("Charge: monthly charge", {line["kind"] for line in found["movements"]})

    def test_a_request_without_an_amount_waits_until_the_amount_is_known(self):
        number = self.enter(PR02, amount=None)
        self.assertNotIn(number, [one["number"] for one in self.file("FW2001")["requests"]])
        self.requests.set_amount(number, "service", pounds(300))
        self.assertEqual(self.request_of("FW2001", number)["asked"], "300.00")

    def without_a_bank_account(self, start, **more):
        """A request of a client whose bank account nobody knows yet, such as a new client."""
        with patch.object(self.tool.bank, "held", return_value=None):
            return self.enter(start, **more)

    def test_a_request_says_that_we_need_the_bank_account(self):
        """Seen on 29 December 2026: we waited for the client, and the portal said only "Received"."""
        number = self.without_a_bank_account(PR02)
        self.assertEqual(self.stage(number), "Waiting for the client")
        found = self.request_of("FW2001", number)
        self.assertEqual((found["step"], found["needed"]), ("Received", ["bank account"]))
        self.requests.use_held_bank_account(number, "service")
        found = self.request_of("FW2001", number)
        self.assertEqual((found["step"], found["needed"]), ("Being checked", []))

    def test_a_new_bank_account_is_not_asked_for_twice(self):
        """Empty from the moment when Customer Services has typed it in, also during the call back and the extra days. Until then "bank" stays empty."""
        with patch.object(self.tool.bank, "held", return_value=None):
            number = self.enter(PR02)
        name, sort_code, full = PR12["new_bank_account"]
        self.requests.set_new_bank_account(number, "service", "Priya Nambiar", sort_code, full)
        states = []
        for step in (lambda: None, lambda: self.requests.call_back(number, "service", full[-4:]), lambda: self.move(2027, 1, 8, 10)):
            step()
            states.append((self.requests.bank_of(self.requests.one(number))["state"], self.request_of("FW2001", number)["needed"]))
        self.assertEqual([needed for _, needed in states], [[], [], []], states)
        self.assertEqual(len({state for state, _ in states}), 3, states)

    def test_nothing_is_needed_from_the_client_while_it_is_our_turn(self):
        for number in (self.enter(PR05), self.without_a_bank_account(PR02, identity_passed=False)):
            client = self.requests.one(number)["client_id"]
            self.assertEqual((self.request_of(client, number)["step"], self.request_of(client, number)["needed"]), ("Being checked", []))
        number = self.without_a_bank_account(PR11)
        self.requests.end(number, "service", "The client changed their mind")
        self.assertEqual((self.request_of("FW1005", number)["step"], self.request_of("FW1005", number)["needed"]), ("Ended", []))

    def test_late_begins_on_the_first_working_day_after_the_aim(self):
        number = self.enter(PR02, identity_passed=False)
        aim = date.fromisoformat(self.request_of("FW2001", number)["aim"])
        self.assertEqual(aim, date(2027, 1, 7))
        for day, late in ((7, False), (8, True)):
            self.move(2027, 1, day, 10)
            self.assertEqual(self.request_of("FW2001", number)["late"], late)

    def test_only_a_mistake_that_customer_services_confirmed_is_named(self):
        self.tool.mistakes.look()
        found = {row["account"]: row for row in self.tool.mistakes.all()}
        self.assertEqual([file["checking"] for file in self.files().values() if file["checking"]], [])
        for account in ("AC1018-1", "AC2005-1"):
            self.tool.mistakes.say_yes(found[account]["number"], "service")
        files = self.files()
        self.assertEqual(files["FW1018"]["checking"], [{"day": "2026-11-09", "account": "AC1018-1", "kind": "Withdrawal", "amount": "-8900.00"}])
        self.assertEqual(files["FW2005"]["checking"], [{"day": "2026-10-06", "account": "AC2005-1", "kind": "Charge: opening an account", "amount": "-150.00"}])
        for client, file in files.items():
            for line in file["checking"]:
                self.assertIn(line, [{name: move[name] for name in line} for move in file["movements"]], client)


class NoSignTest(FilesTest):
    def test_a_stop_changes_nothing_in_any_file(self):
        """Nobody outside the AML team can learn of a stop from the portal (document 16)."""
        first, _ = self.approved(PR02)
        waiting = self.enter(PR05)
        before = json.dumps(self.files())
        for client in ("FW2001", "FW1009", "FW1001"):
            self.tool.stops.set(client, "mlro", payments=True, charges=False)
        self.assertEqual([self.stage(number) for number in (first, waiting)], ["On hold", "On hold"])
        self.assertEqual(json.dumps(self.files()), before)
        self.move(2027, 1, 29, 10)
        stopped = json.dumps(self.files())
        for client in ("FW2001", "FW1009", "FW1001"):
            self.tool.stops.set(client, "mlro", payments=False, charges=False)
        self.assertEqual(json.dumps(self.files()), stopped)

    def test_what_we_need_is_the_same_with_and_without_a_stop(self):
        """For a stopped client our message waits for a person. The file must not show that."""
        with patch.object(self.tool.bank, "held", return_value=None):
            free = self.enter(PR02)
            self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
            stopped = self.enter(PR02, amount=pounds(100))
            self.tool.messages.look()
            found = {number: self.request_of("FW2001", number) for number in (free, stopped)}
        self.assertEqual({row["state"] for row in self.tool.messages.all(kind="N2", request=stopped)}, {"Waits for Customer Services"})
        self.assertEqual([(one["step"], one["needed"]) for one in found.values()], [("Received", ["bank account"])] * 2)

    def test_no_word_of_a_hidden_matter(self):
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=True)
        self.enter(PR02, warning="A caller told the client what to say")
        words = json.dumps({client: file | {"bank": None} for client, file in self.files().items()}).lower()  # the name on a bank account can be "Holdings Ltd"
        for word in ("hold", "stop", "aml", "mlro", "warning", "reason", "caller", "rating", "suspic", "teamleader", "hollis"):
            self.assertIsNone(re.search(rf"\b{word}", words), word)


class NewClientTest(DoorTest):
    def test_a_new_account_that_waits_for_its_first_money_has_a_file_too(self):
        self.assertNotIn("FW3001", self.tool.portal_files.all())
        self.opened()
        file = self.tool.portal_files.all()["FW3001"]
        account, = file["accounts"]
        self.assertEqual({name: account[name] for name in ("account", "product", "option", "opened", "units", "invested", "cash", "total", "values")},
                         {"account": "AC3001-1", "product": "Investment Account", "option": "Steady", "opened": None, "units": "0.0000", "invested": "0.00", "cash": "0.00", "total": "0.00", "values": []})
        self.assertEqual((file["movements"], file["requests"], file["bank"], file["pension"], file["checking"]), ([], [], None, None, []))

    def test_an_account_that_was_taken_back_is_not_shown(self):
        self.opened()
        self.assertTrue(self.back())
        self.assertEqual(self.tool.portal_files.all()["FW3001"]["accounts"], [])


class WriteTest(FilesTest):
    def setUp(self):
        super().setUp()
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.inbox = Path(place.name) / "inbox"

    def there(self):
        return {file.name: file.read_text(encoding="utf-8") for file in (self.inbox / "core-admin").iterdir()}

    def test_all_files_are_written_whole_each_time(self):
        self.assertTrue(self.tool.portal_files.write(self.inbox))
        first = self.there()
        self.assertEqual({name: json.loads(words) for name, words in first.items()}, {f"{client}.json": file for client, file in self.files().items()})
        self.now = self.now.replace(minute=1)
        self.assertTrue(self.tool.portal_files.write(self.inbox))
        self.assertEqual({json.loads(words)["made_at"] for words in self.there().values()}, {"2027-01-04T10:01"})

    def test_when_another_tool_does_not_answer_the_last_files_stay(self):
        self.tool.portal_files.write(self.inbox)
        before = self.there()
        with patch.object(type(self.tool.crm), "client", side_effect=NoAnswer("silent")), patch.object(type(self.tool.crm), "people", side_effect=NoAnswer("silent")):
            self.assertFalse(self.tool.portal_files.write(self.inbox))
        self.assertEqual(self.there(), before)

    def test_a_file_that_windows_refuses_does_not_stop_the_tool(self):
        with patch("app.portal_files.os.replace", side_effect=PermissionError(13, "in use")):
            self.assertFalse(self.tool.portal_files.write(self.inbox))
        self.assertTrue(self.tool.portal_files.write(self.inbox))
        self.assertEqual([name for name in self.there() if not name.endswith(".json")], [])

    def test_nothing_is_written_as_long_as_no_folder_is_named(self):
        self.assertIsNone(main.model.portal_inbox())
        with patch("app.model._setting", return_value="../somewhere"):
            self.assertEqual(main.model.portal_inbox(), main.PROJECT / "../somewhere")


if __name__ == "__main__":
    unittest.main()
