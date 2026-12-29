"""The link with the payments tool: what it reads, what it reports, and the money that it books."""
import json
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient
from helpers import AppTest, pounds, words
from test_payments import HOLLIS, LEADER, PR02, PR05, PR15, PaymentTest

from app import main, model
from app.database import NotPossible
from app.stand_in import NoAnswer

KEY = "a key that this test made, for the payments tool"
AT = "2027-01-04 10:00"
MONEY = {"line": "L-1", "client_id": "FW1021", "amount": "800.00", "arrived": "2027-01-04"}
BOOK = MONEY | {"sender": "Simon Brackenfold", "at": AT}


class LinkTest(AppTest, PaymentTest):
    joined, key = True, KEY

    def open(self, **parts):
        super().open(**parts | {"payments_joined": self.joined})

    def start(self):
        super().start()
        self.requests, self.approvals, self.payments = self.tool.requests, self.tool.approvals, self.tool.payments
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, payments_key=self.key, crm_key=KEY)
        self.door = TestClient(self.app)
        self.count = 0

    def call(self, method, address, body=None, key=KEY):
        return self.door.request(method, f"/link/payments{address}", json=body, headers={"Authorization": f"Bearer {key}"})

    def read(self, address=""):
        answer = self.call("GET", address)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def tell(self, event, status=200, **more):
        self.count += 1
        body = {"id": f"E-{self.count}", "event": event, "at": AT} | more
        answer = self.call("POST", "/events", body)
        self.assertEqual(answer.status_code, status, answer.text)
        if status == 200:
            self.assertEqual(answer.json(), {"done": True})
        return answer

    def money(self, step, body, status=200, **changed):
        answer = self.call("POST", f"/money-in/{step}", body | changed)
        self.assertEqual(answer.status_code, status, answer.text)
        return answer.json() if status == 200 else None

    def listed(self, number):
        return next(row for row in self.read()["payments"] if row["number"] == number)

    def news(self):
        return [(row["update"], row["client"], row["reference"]) for row in self.door.get("/link/updates", headers={"Authorization": f"Bearer {KEY}"}).json()["updates"]]

    def needs(self, name):
        return words(self.sign_in(name).get("/")).split("Needs you")[-1]


class DoorTest(LinkTest):
    def test_without_the_right_key_nothing_is_read_or_booked(self):
        for method, address in (("GET", ""), ("GET", "/days/2027-01-04"), ("POST", "/events"), ("POST", "/money-in/check"), ("POST", "/money-in/book")):
            for key in ("", "a wrong key that is long enough"):
                self.assertEqual(self.call(method, address, BOOK if method == "POST" else None, key).status_code, 401, address)
        self.assertEqual(self.tool.money_in.all(), [])

    def test_a_message_in_another_form_is_refused(self):
        _, number = self.approved(PR02)
        right = {"id": "E-1", "event": "sent", "payment": number, "at": AT}
        for wrong in ({"event": "paid"}, {"id": ""}, {"payment": "P-9999"}, {"payment": 1}, {"at": "today"}, {"at": "2027-01-05 10:00"}, {"note": "more"}):
            self.assertEqual(self.call("POST", "/events", right | wrong).status_code, 422, wrong)
        self.assertEqual(self.call("POST", "/events", [1]).status_code, 422)
        for wrong in ({"amount": 800}, {"amount": "800"}, {"amount": "0.00"}, {"amount": "-1.00"}, {"arrived": "2027-01-05"}, {"line": ""}, {"client_id": None}):
            self.assertEqual(self.call("POST", "/money-in/book", BOOK | wrong).status_code, 422, wrong)
        self.assertEqual(self.call("GET", "/days/yesterday").status_code, 422)
        self.assertEqual(self.listed(number)["state"], "Ready")

    def test_the_setting_is_off(self):
        self.assertFalse(model.payments_link())


class NoKeyTest(LinkTest):
    key = None

    def test_a_tool_that_was_started_without_a_key_refuses_every_call(self):
        for key in ("", "None", KEY):
            self.assertEqual(self.call("GET", "", key=key).status_code, 401)


class ReadingTest(LinkTest):
    def test_everything_of_this_moment(self):
        _, number = self.approved(PR05)
        found = self.read()
        self.assertEqual(set(found), {"payments", "clients", "people", "bank_accounts", "accounts", "typed_in", "book_is_right", "sending_stopped"})
        payment = found["payments"][0]
        self.assertEqual({name: payment[name] for name in ("number", "replaces", "kind", "client_id", "account", "before_tax", "tax", "for_client", "held", "same_day", "state", "asked_on")},
                         {"number": number, "replaces": None, "kind": "Withdrawal", "client_id": "FW1009", "account": "AC1009-1", "before_tax": "10000.00", "tax": "1952.67", "for_client": "8047.33",
                          "held": "8047.33", "same_day": False, "state": "Ready", "asked_on": "2027-01-04"})
        self.assertEqual([(one["who"], one["role"]) for one in payment["approvals"]], [LEADER])
        self.assertIn({"client_id": "FW1009", "name": "Sir Alastair Penhallow", "type": "Individual", "product": "Personal Pension"}, found["clients"])
        self.assertIn({"client_id": "FW1009", "role": "Client", "name": "Alastair Penhallow"}, found["people"])
        bank = next(row for row in found["bank_accounts"] if row["client_id"] == "FW1009")
        self.assertEqual({name: payment[name] for name in ("name", "sort_code", "full_number", "confirmed_on", "usable_from")}, {name: bank[name] for name in bank if name != "client_id"})
        self.assertIn({"number": "AC1009-1", "client_id": "FW1009", "product": "Personal Pension", "status": "Open", "monthly": False, "took_money": False}, found["accounts"])
        self.assertEqual((found["book_is_right"], found["sending_stopped"], found["typed_in"]), (True, False, []))

    def test_a_stop_shows_only_on_hold_and_never_a_reason(self):
        _, number = self.approved(PR02)
        before = self.read()
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        after = self.read()
        self.assertEqual(after["payments"][0]["state"], "On hold")
        after["payments"][0]["state"] = "Ready"
        self.assertEqual(before, after)

    def test_the_switch(self):
        self.approved(PR02)
        self.tool.switches.stop(*HOLLIS)
        found = self.read()
        self.assertEqual((found["sending_stopped"], found["payments"][0]["state"]), (True, "Ready"))

    def test_a_replaced_bank_account_is_not_given(self):
        _, number = self.approved(PR02)
        self.tell("sent", payment=number)
        self.tell("came_back", payment=number, kind="Account closed")
        self.assertNotIn("FW2001", [row["client_id"] for row in self.read()["bank_accounts"]])

    def test_the_pots_at_the_end_of_a_day(self):
        before = self.read("/days/2027-01-04")
        self.assertEqual((before["fund_net"], before["charges_released"], before["charges"], before["pots"]["tax"]), ("0.00", False, [], "0.00"))
        self.assertEqual(self.read("/days/2026-12-31")["fund_net"], "0.00")  # the opening values were not sold that day
        self.approved(PR05)
        self.tool.runs.release(self.tool.runs.waiting()[0]["row"], *HOLLIS)
        after = self.read("/days/2027-01-04")
        self.assertEqual(after["pots"]["tax"], "1952.67")
        self.assertEqual(pounds(after["pots"]["going_out"]) - pounds(before["pots"]["going_out"]), pounds("8047.33"))
        self.assertTrue(after["charges_released"])
        self.assertEqual(after["charges"], [["Charge for December 2026", after["pots"]["charges"]]])
        self.assertEqual(pounds(after["fund_net"]), 10000 + pounds(after["pots"]["charges"]))


class EventTest(LinkTest):
    def test_sent(self):
        request, number = self.approved(PR02)
        self.tell("sent", payment=number)
        self.assertEqual((self.stage(request), self.in_pot("going_out", "AC2001-1"), self.listed(number)["held"]), ("Paid", 0, "0.00"))
        self.assertEqual([row["kind"] for row in self.tool.messages.all(request=request)][-1], "N4")
        self.assertIn(("Payment sent", "FW2001", request), self.news())
        self.book_is_right()

    def test_a_fact_from_the_bank_counts_also_after_a_stop(self):
        request, number = self.approved(PR02)
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        self.tool.switches.stop(*HOLLIS)
        self.tell("sent", payment=number)
        self.assertEqual((self.listed(number)["state"], self.in_pot("going_out", "AC2001-1")), ("Sent", 0))

    def test_the_same_message_twice_changes_nothing(self):
        _, number = self.approved(PR02)
        self.tell("sent", payment=number, id="same")
        lines = len(self.book.lines())
        self.tell("sent", payment=number, id="same")
        self.assertEqual(len(self.book.lines()), lines)
        self.tell("came_back", 409, payment=number, id="same", kind="Not said")  # the same number for something else
        self.assertEqual(self.listed(number)["state"], "Sent")

    def test_the_same_day_charge_goes_by_the_day_of_sending(self):
        self.approved(PR15)
        self.move(2027, 1, 5, 9, 0)
        self.tell("sent", payment="P-0001")  # it was sent yesterday, and we hear it today
        self.assertEqual([row["kind"] for row in self.tool.other_charges.all()], ["Same-day payment"])
        self.assertEqual(self.payments.one("P-0001")["sent_on"], "2027-01-04")
        self.assertEqual(self.read("/days/2027-01-04")["pots"]["going_out"], "3100.00")

    def test_refused_by_the_bank(self):
        request, number = self.approved(PR05)
        self.tell("refused", payment=number, text="ACCOUNT CLOSED")
        self.assertEqual((self.listed(number)["state"], self.listed(number)["held"], self.in_pot("going_out", "AC1009-1")), ("Refused by the bank", "8047.33", pounds("8047.33")))
        self.assertEqual(self.requests.client_sees(request), "Came back")
        self.assertIn(f"The bank refused payment {number}", self.needs("service"))
        self.assertIn(("Payment refused by the bank", "FW1009", request), self.news())
        self.assertNotIn("Payment sent", [text for text, *_ in self.news()])
        self.assertNotIn("ACCOUNT CLOSED", json.dumps(self.news()))
        self.book_is_right()
        self.requests.set_new_bank_account(request, "service", "Alastair Penhallow", "ZZ-00-07", "30481234")
        self.requests.call_back(request, "service", "1234")
        again = self.approvals.approve(request, *LEADER)
        self.move(2027, 1, 8, 10, 0)
        self.assertEqual((self.listed(again)["replaces"], self.listed(again)["tax"], self.listed(number)["held"]), (number, "1952.67", "0.00"))  # nothing was sent, so the new number carries the tax

    def test_came_back(self):
        request, number = self.approved(PR02)
        self.tell("came_back", 409, payment=number, kind="Account closed")  # it was never sent
        self.tell("sent", payment=number)
        self.tell("came_back", payment=number, kind="Account closed")
        self.assertEqual((self.listed(number)["state"], self.in_pot("going_out", "AC2001-1")), ("Came back", 2500))
        self.assertIn(f"Payment {number} came back: account closed", self.needs("service"))
        self.assertIn(("Payment came back", "FW2001", request), self.news())
        self.assertNotIn("closed", json.dumps(self.news()))
        self.book_is_right()

    def test_nobody_asks_the_client_before_the_reason_is_known(self):
        request, number = self.approved(PR02)
        self.tell("sent", payment=number)
        self.tell("came_back", payment=number, kind="Not said")
        self.assertNotIn(request, self.needs("service"))
        self.assertIn("Do not call or write to the client now", words(self.sign_in("service").get(f"/requests/{request}")))
        self.tell("return_reason", payment=number, kind="Number wrong")
        self.assertIn(f"Payment {number} came back: number wrong", self.needs("service"))

    def test_after_a_death_only_client_care_gets_the_task(self):
        request, number = self.approved(PR02)
        self.tell("sent", payment=number)
        messages = len(self.tool.messages.all())
        self.tell("came_back", payment=number, kind="Client may have died")
        self.tool.run()
        self.assertEqual(len(self.tool.messages.all()), messages)
        self.assertNotIn(request, self.needs("service"))
        self.assertNotIn("died", words(self.sign_in("service").get(f"/requests/{request}")))
        self.assertIn("may have died", self.needs("clientcare"))
        task = self.tool.payments_link.tasks(done_by=None)[0]["row"]
        self.assertEqual(self.sign_in("service").get(f"/tasks/{task}").status_code, 404)
        self.assertEqual(self.sign_in("service").post(f"/tasks/{task}/pass-on").status_code, 404)
        self.assertEqual(self.sign_in("clientcare").post(f"/tasks/{task}/pass-on", follow_redirects=False).status_code, 303)
        self.assertNotIn("may have died", self.needs("clientcare"))
        self.assertIn(f"Payment {number} came back", self.needs("service"))

    def test_a_death_that_is_known_later(self):
        request, number = self.approved(PR02)
        self.tell("sent", payment=number)
        self.tell("came_back", payment=number, kind="Not said")
        self.tell("return_reason", payment=number, kind="Client may have died")
        self.assertIn("may have died", self.needs("clientcare"))
        self.tell("return_reason", payment=number, kind="Account closed")  # it was read wrongly
        self.assertNotIn("may have died", self.needs("clientcare"))
        self.assertIn(request, self.needs("service"))

    def test_a_part_was_not_paid(self):
        request, number = self.approved(PR05)
        self.tell("sent", payment=number)
        self.tell("not_paid", payment=number, amount="18.00", difference="D-0001")
        self.tell("not_paid", payment=number, amount="18.00", difference="D-0001")  # another message about the same difference
        self.assertEqual((self.listed(number)["state"], self.listed(number)["tax"], self.in_pot("going_out", "AC1009-1")), ("Sent", "1952.67", 18))
        self.tell("not_paid", 409, payment=number, amount="8029.34", difference="D-0002")  # more than was sent
        self.assertEqual(self.requests.client_sees(request), "Paid")
        file = self.tool.portal_files.all()["FW1009"]
        self.assertEqual(file["requests"][0]["paid"], "8029.33")
        self.assertIn(("Withdrawal returned", "18.00"), [(row["kind"], row["amount"]) for row in file["movements"]])
        mistake = next(row for row in self.tool.mistakes.all(rule="E3") if row["account"] == "AC1009-1")
        self.assertEqual((mistake["pounds"], len([row for row in self.tool.mistakes.all() if row["account"] == "AC1009-1"])), (18, 1))
        self.tool.mistakes.say_yes(mistake["number"], "service")
        missing = self.requests.one(self.tool.mistakes.one(mistake["number"])["request"])
        self.assertEqual((missing["amount"], missing["whole_amount"], missing["asked_on"]), (18, 10000, "2027-01-04"))
        again = self.approvals.approve(missing["number"], *LEADER)
        self.assertEqual((self.listed(again)["kind"], self.listed(again)["tax"], self.listed(again)["for_client"]), ("Missing part of a withdrawal", "0.00", "18.00"))
        self.tell("sent", payment=again)
        self.assertEqual((self.in_pot("going_out", "AC1009-1"), self.tool.mistakes.one(mistake["number"])["state"]), (0, "Put right"))
        self.book_is_right()

    def test_nothing_of_it_was_paid(self):
        request, number = self.approved(PR02)
        self.tell("sent", payment=number)
        self.tell("not_paid", payment=number, amount="2500.00", difference="D-0001")
        self.assertEqual(self.requests.client_sees(request), "Being checked")
        mistake = next(row for row in self.tool.mistakes.all(rule="E3") if row["account"] == "AC2001-1")
        self.tool.mistakes.say_yes(mistake["number"], "service")
        again = self.approvals.approve(self.tool.mistakes.one(mistake["number"])["request"], *LEADER)
        self.assertEqual(self.requests.client_sees(request), "Approved")
        self.tell("sent", payment=again)
        self.assertEqual(self.requests.client_sees(request), "Paid")
        self.assertEqual({row["number"]: row["paid"] for row in self.tool.portal_files.all()["FW2001"]["requests"]}[request], "2500.00")

    def test_a_message_that_does_not_fit_is_a_task_and_books_nothing(self):
        _, number = self.approved(PR02)
        self.payments.cancel(number, "teamleader", "The client changed the amount")
        lines = len(self.book.lines())
        answer = self.tell("sent", 409, payment=number, id="late").json()
        self.assertEqual((answer["done"], number in answer["words"]), (False, True))
        self.tell("sent", 409, payment=number, id="late")
        self.assertEqual(len(self.book.lines()), lines)
        self.assertEqual(self.needs("payments").count(f"The bank's answer about {number} does not fit"), 1)

    def test_a_released_payment_cannot_be_cancelled_here(self):
        _, number = self.approved(PR02)
        self.tell("released", payment=number)
        self.refused("This payment is with the bank now", self.payments.cancel, number, "teamleader", "The client changed the amount")
        self.tell("sent", payment=number)

    def test_the_tax_and_the_charges_move_on(self):
        self.approved(PR05)
        self.tool.runs.release(self.tool.runs.waiting()[0]["row"], *HOLLIS)
        charges = self.read("/days/2027-01-04")["pots"]["charges"]
        self.tell("moved", pot="tax", amount="1952.67", what="Tax for HMRC", payment="F-0001")
        self.tell("moved", pot="charges", amount=charges, what="Charges to Fernhaven", payment="F-0002")
        pots = self.read("/days/2027-01-04")["pots"]
        self.assertEqual((pots["tax"], pots["charges"]), ("0.00", "0.00"))
        self.tell("moved", 409, pot="tax", amount="0.01", what="Tax for HMRC", payment="F-0003")
        self.tell("moved", 422, pot="cash", amount="1.00", what="Tax for HMRC", payment="F-0004")
        kinds = {row["kind"] for row in self.tool.portal_files.all()["FW1009"]["movements"]}
        self.assertNotIn("Tax for HMRC", kinds)  # the client sees the tax with the payment, and not when it moves on
        self.book_is_right()

    def test_the_oldest_money_moves_first(self):
        self.approved(PR05)
        self.tool.runs.release(self.tool.runs.waiting()[0]["row"], *HOLLIS)
        first = next(line for line in self.book.lines(pot="charges"))
        self.tell("moved", pot="charges", amount=f"{first['pounds']:.2f}", what="Charges to Fernhaven", payment="F-0002")
        self.assertNotIn(first["account"], self.book.pots("charges"))

    def test_charges_below_zero(self):
        self.tool.mistakes.look()
        given = next(row for row in self.tool.mistakes.all(rule="E1"))
        self.tool.mistakes.say_yes(given["number"], "service")
        self.tool.mistakes.approve(given["number"], *LEADER)
        self.assertEqual(self.read("/days/2027-01-04")["pots"]["charges"], f"-{given['pounds']:.2f}")
        self.tell("moved", pot="charges", amount=f"-{given['pounds']:.2f}", what="Charges to Fernhaven", payment="F-0001")
        self.assertEqual(self.read("/days/2027-01-04")["pots"]["charges"], "0.00")

    def test_tax_relief_arrives(self):
        self.money("book", MONEY | {"client_id": "FW1009", "amount": "1000.00", "sender": "Alastair Penhallow", "at": AT})
        self.assertEqual(self.tool.money_in.relief_expected("AC1009-1"), 250)
        worth = self.worth("AC1009-1")
        self.tell("relief", line="L-9", parts=[["FW1009", "250.00"]])
        self.assertEqual((self.tool.money_in.relief_expected("AC1009-1"), self.worth("AC1009-1") - worth), (0, 250))
        self.assertIn(("Tax relief", "250.00"), [(row["kind"], row["amount"]) for row in self.tool.portal_files.all()["FW1009"]["movements"]])
        self.tell("relief", 422, line="L-10", parts=[["FW9999", "200.00"]])
        self.book_is_right()

    def test_a_task(self):
        self.tell("task", team="Customer Services", client_id="FW1021", text="800 pounds came in. Ask the client if it is theirs.")
        self.assertIn("800 pounds came in", self.needs("service"))
        self.assertNotIn("800 pounds came in", self.needs("payments"))
        task = self.tool.payments_link.tasks(done_by=None)[0]["row"]
        self.assertIn("Brackenfold Joinery Ltd", words(self.sign_in("service").get(f"/tasks/{task}")))
        self.assertEqual(self.sign_in("payments").post(f"/tasks/{task}/done").status_code, 404)
        self.sign_in("service").post(f"/tasks/{task}/done")
        self.assertNotIn("800 pounds came in", self.needs("service"))
        self.tell("task", 422, team="AML team", client_id=None, text="Look at this")
        self.tell("task", 422, team="Payments", client_id="FW9999", text="Look at this")


class MoneyInTest(LinkTest):
    def test_a_question_books_nothing(self):
        lines = len(self.book.lines())
        self.assertEqual(self.money("check", MONEY), {"answer": "fine", "words": ""})
        for changed, name in (({"client_id": "FW9999"}, "no_open_account"), ({"amount": "1.00", "client_id": "FW1002"}, "below_smallest"), ({"amount": "20000.01", "client_id": "FW1002"}, "isa_year")):
            found = self.money("check", MONEY | changed)
            self.assertEqual((found["answer"], bool(found["words"])), (name, True))
        self.assertEqual((len(self.book.lines()), self.tool.money_in.all()), (lines, []))

    def test_one_line_is_booked_once(self):
        worth = self.worth("AC1021-1")
        for _ in range(2):
            self.assertEqual(self.money("book", BOOK), {"answer": "fine", "words": ""})
        self.assertEqual(self.worth("AC1021-1") - worth, 800)
        for changed in ({"client_id": "FW1002"}, {"amount": "801.00"}):
            self.assertEqual(self.money("book", BOOK, **changed)["answer"], "booked_already")
        self.assertEqual([row["sender"] for row in self.tool.money_in.all()], ["Simon Brackenfold"])
        self.assertIn(("Payment received", "FW1021", "AC1021-1"), self.news())
        self.assertEqual(self.read()["typed_in"], [])
        self.book_is_right()

    def test_a_booked_line_does_not_count_twice_in_the_yearly_limit(self):
        line = MONEY | {"client_id": "FW1002", "amount": "12000.00"}
        self.money("book", line | {"sender": "x", "at": AT})
        self.assertEqual(self.money("check", line)["answer"], "fine")
        self.assertEqual(self.money("check", line | {"line": "L-2"})["answer"], "isa_year")

    def test_against_the_rules_nothing_is_kept_here(self):
        self.assertEqual(self.money("book", BOOK | {"client_id": "FW1002", "amount": "20000.01"})["answer"], "isa_year")
        self.assertEqual(self.tool.money_in.all(), [])

    def test_when_no_money_may_move_the_answer_is_not_now(self):
        with patch.object(type(self.tool), "money_may_not_move", return_value="The money book does not add up."):
            self.money("book", BOOK, 503)
            self.tell("relief", 503, line="L-9", parts=[["FW1009", "200.00"]])
        self.assertEqual(self.tool.money_in.all(), [])
        with patch.object(type(self.tool.crm), "clients", side_effect=NoAnswer("silent")):
            self.assertEqual(self.call("GET", "").status_code, 503)


class ByHandTest(LinkTest):
    def test_nobody_marks_a_payment_or_types_in_money_any_more(self):
        _, number = self.approved(PR02)
        hollis = self.sign_in("payments")
        page = hollis.get("/payments").text
        self.assertIn("The payments tool sends these payments", words(page))
        for button in (f"/payments/{number}/sent", f"/payments/{number}/came-back", 'action="/money-in"'):
            self.assertNotIn(button, page)
        hollis.post(f"/payments/{number}/sent")
        hollis.post(f"/payments/{number}/came-back")
        self.assertEqual(self.listed(number)["state"], "Ready")
        with self.assertRaises(NotPossible):
            self.tool.money_in.enter("AC1021-1", date(2027, 1, 4), pounds(800), "Simon Brackenfold", *HOLLIS)
        self.assertNotIn("to send, together", self.needs("payments"))


class BeforeTheJoiningTest(LinkTest):
    joined = False

    def test_money_typed_in_before_is_on_one_list(self):
        self.tool.money_in.enter("AC1021-1", date(2027, 1, 4), pounds(800), "Brackenfold Joinery Ltd", *HOLLIS)
        self.assertEqual(self.read()["typed_in"], [{"number": 1, "arrived": "2027-01-04", "amount": "800.00", "sender": "Brackenfold Joinery Ltd", "client_id": "FW1021", "state": "In the account"}])

    def test_by_hand_goes_on_as_before(self):
        _, number = self.approved(PR02)
        self.sign_in("payments").post(f"/payments/{number}/sent")
        self.assertEqual(self.payments.one(number)["state"], "Sent")


if __name__ == "__main__":
    unittest.main()
