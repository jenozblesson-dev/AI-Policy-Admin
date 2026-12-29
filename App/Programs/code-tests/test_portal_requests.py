""""Take money out" in the client portal: the sum before the client sends, and the request itself."""
import json
import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
from helpers import AppTest, pounds, words
from test_messages import SENT
from test_payments import LEADER, PR02, PR11, PaymentTest

from app import main
from app.stand_in import NoAnswer

KEY = "a key that this test made, for the two calls"
ISA = {"client": "FW2001", "account": "AC2001-1", "amount": "2500.00", "same_day": False, "pension_wise": None, "other_holder_must_agree": False}
PENSION = ISA | {"client": "FW1009", "account": "AC1009-1", "amount": "10000.00", "pension_wise": "I had one"}
FORM = {"form": "form-1", "proof": "The sign-in counts"}


class CallTest(AppTest, PaymentTest):
    calls_key = KEY

    def start(self):
        super().start()
        self.requests, self.approvals, self.payments, self.messages = self.tool.requests, self.tool.approvals, self.tool.payments, self.tool.messages
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, calls_key=self.calls_key)
        self.door = TestClient(self.app)

    def ask(self, address, body, key=KEY):
        return self.door.post(address, json=body, headers={"Authorization": f"Bearer {key}"})

    def answer(self, address, start, **changed):
        answer = self.ask(address, start | changed)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def estimate(self, start=ISA, **changed):
        return self.answer("/estimate", start, **changed)

    def send(self, start=ISA, **changed):
        return self.answer("/requests", start | FORM, **changed)

    def why_not(self, start=ISA, **changed):
        return self.estimate(start, **changed)["not_possible"]


class KeyTest(CallTest):
    def test_without_the_right_key_nothing_is_read_or_saved(self):
        for address in ("/estimate", "/requests"):
            for key in ("", "a wrong key that is long enough"):
                answer = self.ask(address, ISA | FORM, key)
                self.assertEqual((answer.status_code, answer.json()), (401, {"error": "not allowed"}))
            self.assertEqual(self.door.post(address, content=b"no json").status_code, 401)
        self.assertEqual(len(self.requests.all()), 2)

    def test_a_question_in_another_form_is_refused(self):
        for changed in ({"client": 1}, {"amount": "2500"}, {"amount": "-1.00"}, {"amount": "all"}, {"same_day": "no"}, {"pension_wise": "Maybe"}, {"note": "hello"}, {"proof": "Trust me"}, {"form": ""}, {"form": "x" * 201}):
            self.assertEqual(self.ask("/requests", ISA | FORM | changed).status_code, 422, changed)
        self.assertEqual(self.ask("/requests", ISA).status_code, 422)
        self.assertEqual(self.ask("/estimate", [1]).status_code, 422)
        self.assertEqual(len(self.requests.all()), 2)

    def test_no_answer_when_the_client_records_are_silent(self):
        with patch.object(type(self.tool.crm), "client", side_effect=NoAnswer("silent")), patch.object(type(self.tool.crm), "people", side_effect=NoAnswer("silent")):
            self.assertEqual(self.ask("/requests", PENSION | FORM).status_code, 503)
        self.assertEqual(len(self.requests.all()), 2)


class NoKeyTest(CallTest):
    calls_key = None

    def test_a_tool_that_was_started_without_a_key_refuses_every_call(self):
        for key in ("", "None", KEY):
            self.assertEqual(self.ask("/estimate", ISA, key).status_code, 401)


class EstimateTest(CallTest):
    def test_an_isa(self):
        self.assertEqual(self.estimate(), {"before_tax": "2500.00", "charges": [], "tax": "0.00", "for_client": "2500.00", "aim": "2027-01-07"})
        self.assertEqual(len(self.requests.all()), 2)

    def test_a_pension_with_its_tax(self):
        self.assertEqual(self.estimate(PENSION), {"before_tax": "10000.00", "charges": [], "tax": "1952.67", "for_client": "8047.33", "aim": "2027-01-18"})

    def test_everything_has_one_line_for_the_monthly_charge(self):
        found = self.estimate(client="FW1005", account="AC1005-1", amount="everything")
        self.assertEqual((found["before_tax"], found["charges"]), ("18118.38", [{"kind": "monthly charge", "until": "2027-01-04", "amount": "7.62"}]))
        self.tool.other_charges.paper_statements("AC1005-1", "service", "By phone")
        self.assertIn({"kind": "paper statements", "until": None, "amount": "10.00"}, self.estimate(client="FW1005", account="AC1005-1", amount="everything")["charges"])

    def test_the_same_day(self):
        found = self.estimate(same_day=True)
        self.assertEqual((found["aim"], found["charges"], found["for_client"]), ("2027-01-04", [{"kind": "same-day payment", "until": None, "amount": "25.00"}], "2500.00"))
        self.assertEqual(self.why_not(same_day=True, amount="everything"), "same day")
        for when in (datetime(2027, 1, 4, 15), datetime(2027, 1, 9, 9)):  # too late, and a Saturday
            self.now = when
            self.assertEqual(self.why_not(same_day=True), "same day", when)

    def test_an_account_that_is_not_the_clients_or_is_not_open(self):
        for changed in ({"account": "AC1009-1"}, {"account": "AC9999-1"}, {"client": "FW9999"}):
            self.assertEqual(self.why_not(**changed), "account")
        _, payment = self.approved(PR11)
        self.payments.sent(payment, "payments")
        self.assertEqual(self.why_not(client="FW1005", account="AC1005-1"), "account")

    def test_too_young_for_the_pension(self):
        self.assertEqual(self.why_not(PENSION, client="FW1007", account="AC1007-1"), "too young")

    def test_too_much(self):
        worth = self.worth("AC2001-1")
        left = worth - sum(charge.sum.result for charge in self.tool.charges.open("AC2001-1", self.now.date()))
        self.assertEqual(self.estimate(amount=f"{left}")["before_tax"], f"{left}")
        self.assertEqual(self.why_not(amount=f"{left + pounds('0.01')}"), "amount")
        self.assertEqual(self.why_not(amount="0.00"), "amount")
        self.assertEqual(self.why_not(amount=f"{left}", same_day=True), "same day")
        self.enter(PR02)
        self.assertEqual(self.why_not(amount=f"{left - 2499}"), "amount")
        self.assertEqual(self.estimate(amount=f"{left - 2500}")["before_tax"], f"{left - 2500}")
        before = self.tool.charges.everything("AC2001-1", self.now.date())[0].result
        self.assertEqual(self.estimate(amount="everything")["before_tax"], f"{before - 2500}")
        self.enter(PR02, amount=None, everything=True)
        self.assertEqual((self.why_not(amount="1.00"), self.why_not(amount="everything")), ("amount", "amount"))

    def test_the_tax_is_not_known_when_the_simple_rule_does_not_fit(self):
        """The second withdrawal in one tax month."""
        found = self.estimate(client="FW1001", account="AC1001-1", amount="100.00", pension_wise="I had one")
        self.assertEqual((found["tax"], found["for_client"], found["before_tax"]), (None, None, "100.00"))


class RequestTest(CallTest):
    def test_the_request_waits_like_every_other_one(self):
        found = self.send()
        self.assertEqual(found, {"number": "W022", "aim": "2027-01-07"})
        request = self.requests.one("W022")
        self.assertEqual((request["how"], request["client_id"], request["account"], request["amount"], request["asker"], request["entered_by"]),
                         ("portal", "FW2001", "AC2001-1", pounds(2500), "Priya Nambiar", "The client portal"))
        check = self.requests.checks(request)[1]
        self.assertEqual((check.state, check.reason), ("Passed", "Signed in to the client portal with a code."))
        self.assertEqual(self.stage("W022"), "Ready to approve")
        self.assertEqual(self.payments.of_request("W022"), [])
        self.assertEqual(self.messages.all(request="W022", kind="N1")[0]["state"], SENT)
        self.assertEqual(self.approvals.approve("W022", *LEADER), "P-0001")

    def test_call_first(self):
        self.send(proof="Call first")
        check = self.requests.checks(self.requests.one("W022"))[1]
        self.assertEqual(check.state, "Not passed")
        self.assertIn("to confirm this request.", check.reason)
        self.assertEqual(self.stage("W022"), "Needs Customer Services")
        self.requests.confirm_identity("W022", "service")
        self.assertEqual(self.stage("W022"), "Ready to approve")

    def test_the_same_form_again_makes_no_new_request(self):
        first = self.send()
        self.assertEqual(self.send(amount="3000.00"), first)
        self.start()
        self.assertEqual(self.send(), first)
        self.assertEqual(len(self.requests.all()), 3)
        self.assertEqual(self.send(form="form-2", amount="10.00")["number"], "W023")
        self.assertEqual(self.send(client="FW1004", account="AC1004-1")["number"], "W024")  # the same text from another client is another form

    def test_what_is_not_possible_is_not_saved(self):
        self.assertEqual(self.send(amount="9000000.00"), {"not_possible": "amount"})
        self.assertEqual(len(self.requests.all()), 2)
        self.assertEqual(self.send()["number"], "W022")

    def test_a_pension_still_needs_a_person_for_what_the_portal_does_not_ask(self):
        for no, answer in enumerate(("Book it for me", "I had one", "No, thank you"), 22):
            self.send(PENSION, form=f"form-{no}", pension_wise=answer, amount=f"{no}00.00")
            request = self.requests.one(f"W0{no}")
            self.assertIn(answer, request["words"])
            check = self.requests.checks(request)[5]
            self.assertEqual(check.state, "Not passed")
            self.assertNotIn("first withdrawal", check.reason)
            self.assertNotIn("Tell the client about the tax", check.reason)
            self.assertIn("other pension", check.reason.lower().replace("another", "other"))
        self.send(PENSION, form="form-9", pension_wise=None, amount="50.00")
        self.assertIn("first withdrawal", self.requests.checks(self.requests.one("W025"))[5].reason)

    def test_the_other_holder_must_agree_whatever_the_portal_says(self):
        self.send(client="FW1019", account="AC1019-1", amount="100.00", other_holder_must_agree=False)
        check = self.requests.checks(self.requests.one("W022"))[2]
        self.assertEqual(check.state, "Not passed")
        self.assertIn("Elsa Rothwell must also agree", check.reason)

    def test_the_page_of_the_request(self):
        self.send(PENSION, pension_wise="Book it for me")
        page = words(self.sign_in("service").get("/requests/W022"))
        self.assertIn("Client portal, 4 January 2027", page)
        self.assertIn("Pension Wise: Book it for me", page)
        self.assertNotIn('value="portal"', self.sign_in("service").get("/requests/new?client=FW2001").text)  # nobody types one in the name of the portal

    def test_the_request_is_in_the_file_of_the_client(self):
        self.send()
        found = self.tool.portal_files.all()["FW2001"]["requests"][0]
        self.assertEqual((found["number"], found["step"], found["asked"], found["aim"]), ("W022", "Being checked", "2500.00", "2027-01-07"))

    def test_the_number_comes_also_when_the_checks_cannot_run(self):
        with patch.object(type(self.tool.stops), "is_stopped", side_effect=NoAnswer("silent")):
            self.assertEqual(self.send(), {"number": "W022", "aim": "2027-01-07"})


class NoSignTest(CallTest):
    def test_a_stop_changes_no_answer(self):
        """Nobody outside the AML team can learn of a stop from the portal (document 16)."""
        def all_answers():
            return json.dumps([self.estimate(), self.estimate(amount="everything"), self.estimate(same_day=True), self.estimate(amount="99999999.00"), self.estimate(PENSION)])
        before = all_answers()
        for client in ("FW2001", "FW1009"):
            self.tool.stops.set(client, "mlro", payments=True, charges=False)
        self.assertEqual(all_answers(), before)
        self.assertEqual(self.send(), {"number": "W022", "aim": "2027-01-07"})
        self.assertEqual(self.stage("W022"), "On hold")
        after = all_answers()
        self.tool.stops.set("FW2001", "mlro", payments=False, charges=False)
        self.assertEqual(all_answers(), after)


if __name__ == "__main__":
    unittest.main()
