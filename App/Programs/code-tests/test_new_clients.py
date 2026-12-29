"""The accounts of new clients: the section "New clients" of the CRM asks for them through a door of its own."""
import json
import logging
import os
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient
from helpers import AppTest, aml_joined, pounds, words
from test_aml_link import KEY as AML_KEY
from test_aml_link import KNOWN, Part
from test_money_in import MoneyTest
from test_payments import HOLLIS, LEADER

from app import main, new_clients_door
from app.aml_link import Link
from app.stand_in import NoAnswer

KEY = "a key that this test made, for the door"
AT, BACK = "/link/new-accounts", "/link/new-accounts/take-back"
MADE, NOT_MADE, WAS_TAKEN_BACK = {"made": True}, {"made": False, "taken_back": False}, {"made": False, "taken_back": True}
ACCOUNT = "AC3001-1"
APPLICATION = "AP-0001"


def line(**changed):
    """What onboarding sends. The form is the one of its line_for_the_account."""
    return {"application_id": APPLICATION, "opening": 1, "client_id": "FW3001", "product": "Investment Account", "opened_on": "2027-01-04", "first_kind": "Single payment", "first_amount": 5000,
            "option": "Steady", "transfer_wanted": "No", "opening_charge": 150,
            "client": {"client_name": "Greyfold Pumps Ltd", "client_type": "Company", "country": "United Kingdom", "main_contact": "Anselm Greyfold", "email": "anselm.greyfold@mail.example",
                       "phone": "07700 900405", "prefers": "Email"},
            "people": [{"person_id": "FW3001-1", "role": "Director and owner", "full_name": "Anselm Greyfold", "date_of_birth": "1968-03-09", "nationality": "United Kingdom",
                        "country": "United Kingdom", "address": "1 Mill Lane"}]} | changed


class DoorTest(AppTest, MoneyTest):
    mode, key = "practice", KEY

    def setUp(self):
        on = patch("app.model.new_clients", return_value=self.mode)
        on.start()
        self.addCleanup(on.stop)
        super().setUp()

    def start(self):
        super().start()
        self.requests, self.approvals, self.payments = self.tool.requests, self.tool.approvals, self.tool.payments
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, door_key=self.key)
        self.door = TestClient(self.app)

    def ask(self, address, body, key=KEY):
        return self.door.post(address, json=body, headers={"Authorization": f"Bearer {key}"})

    def make(self, **changed):
        answer = self.ask(AT, line(**changed))
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def back(self, opening=1, application=APPLICATION):
        answer = self.ask(BACK, {"application_id": application, "opening": opening})
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()["taken_back"]

    def approve(self, application=APPLICATION, client="FW3001"):
        self.tool.new_clients.approvals.approve(application, client)

    def opened(self):
        self.approve()
        self.assertEqual(self.make(), MADE)


class MakeTest(DoorTest):
    def test_an_approved_client_gets_an_account_that_waits_for_its_first_money(self):
        self.opened()
        account = self.book.account(ACCOUNT)
        self.assertEqual((account["client_id"], account["product"], account["option"], account["status"], account["opened"]),
                         ("FW3001", "Investment Account", "Steady", "Waiting for the first money", "2027-01-04"))
        self.assertEqual(self.tool.crm.client("FW3001")["client_name"], "Greyfold Pumps Ltd")
        self.assertEqual([who["full_name"] for who in self.tool.crm.people("FW3001")], ["Anselm Greyfold"])
        self.assertIn("Greyfold Pumps Ltd", words(self.sign_in("service").get(f"/accounts/{ACCOUNT}")))

    def test_without_a_clear_approval_there_is_no_account(self):
        self.approve("AP-0002", "FW3001")
        self.approve(APPLICATION, "FW3002")
        self.assertEqual(self.make(), NOT_MADE)
        self.assertIsNone(self.book.account(ACCOUNT))
        self.assertIsNone(self.tool.crm.client("FW3001"))

    def test_the_same_line_again_makes_nothing_twice(self):
        self.opened()
        self.start()
        self.assertEqual(self.make(), MADE)
        self.tool.run()
        self.assertEqual(len(self.book.accounts()), 40)
        self.assertEqual([row["about"] for row in self.tool.record.entries(what="Account made")], [ACCOUNT])

    def test_a_known_number_for_another_client_is_a_no(self):
        """It happens when only one of the two tools gets fresh data. A yes would open a client who has no account."""
        self.opened()
        self.approve(APPLICATION, "FW3002")
        self.assertEqual(self.make(client_id="FW3002"), NOT_MADE)
        self.assertEqual(self.make(), MADE)

    def test_the_first_money_opens_it_and_the_charge_waits(self):
        self.opened()
        self.arrived(ACCOUNT, 5000, "Greyfold Pumps Ltd")
        self.assertEqual(self.book.account(ACCOUNT)["status"], "Open")
        self.assertEqual([(row["account"], row["pounds"]) for row in self.tool.other_charges.waiting()], [(ACCOUNT, 150)])
        self.book_is_right()

    def test_a_person_has_no_opening_charge(self):
        self.approve()
        self.make(opening_charge=0)
        self.arrived(ACCOUNT, 5000, "Greyfold Pumps Ltd")
        self.assertEqual(self.tool.other_charges.waiting(), [])

    def test_a_pension_has_its_own_line(self):
        self.approve()
        self.make(product="Personal Pension", opening_charge=0)
        self.assertIsNotNone(self.tool.pensions.of(ACCOUNT))

    def test_no_account_while_the_mlro_stops_the_client(self):
        """The same answer as without an approval."""
        self.approve()
        self.tool.stops.set("FW3001", "mlro", True, False)
        self.assertEqual(self.make(), NOT_MADE)
        self.tool.stops.set("FW3001", "mlro", False, False)
        self.assertEqual(self.make(), MADE)

    def test_a_client_who_has_an_account_already_is_never_changed(self):
        """The door is for new clients only."""
        before = self.tool.crm.client("FW1001")
        self.approve(APPLICATION, "FW1001")
        self.assertEqual(self.make(client_id="FW1001"), NOT_MADE)
        self.assertEqual(self.tool.crm.client("FW1001"), before)

    def test_a_second_application_never_takes_over_an_account(self):
        self.opened()
        self.approve("AP-0002")
        self.assertEqual(self.make(application_id="AP-0002"), NOT_MADE)
        self.assertEqual(self.make(opening=2), NOT_MADE)
        self.assertEqual(len(self.book.accounts(client_id="FW3001")), 1)

    def test_nothing_is_half_made_when_a_file_is_refused(self):
        self.approve()
        with patch.object(self.tool.crm, "take_new_client", side_effect=NoAnswer("away")):
            self.assertEqual(self.ask(AT, line()).status_code, 503)
        self.assertIsNone(self.book.account(ACCOUNT))
        self.assertEqual(self.make(), MADE)


class TakeBackTest(DoorTest):
    def test_an_account_without_money_is_closed_and_never_deleted(self):
        self.opened()
        self.assertTrue(self.back())
        self.assertTrue(self.back())
        account = self.book.account(ACCOUNT)
        self.assertEqual((account["status"], account["closed"]), ("Closed, never opened", "2027-01-04"))
        self.assertEqual([row["about"] for row in self.tool.record.entries(what="Account closed, never opened")], [ACCOUNT])
        self.assertIn("Closed, never opened", words(self.sign_in("service").get(f"/accounts/{ACCOUNT}")))

    def test_the_second_opening_on_the_same_day_makes_a_new_account(self):
        self.opened()
        self.back()
        self.assertEqual(self.make(opening=2), MADE)
        self.assertEqual([(one["number"], one["status"]) for one in self.book.accounts(client_id="FW3001")],
                         [("AC3001-1", "Closed, never opened"), ("AC3001-2", "Waiting for the first money")])

    def test_a_line_for_an_opening_that_was_taken_back_makes_nothing(self):
        """Also when the line comes after the wish to take it back."""
        self.opened()
        self.back()
        self.assertEqual(self.make(), WAS_TAKEN_BACK)
        self.assertTrue(self.back(opening=1, application="AP-0007"))
        self.approve("AP-0007", "FW3007")
        self.assertEqual(self.make(application_id="AP-0007", client_id="FW3007"), WAS_TAKEN_BACK)
        self.assertEqual(self.book.accounts(client_id="FW3007"), [])

    def test_not_when_money_has_arrived(self):
        self.opened()
        self.arrived(ACCOUNT, 5000, "Greyfold Pumps Ltd")
        self.assertFalse(self.back())
        self.assertEqual(self.book.account(ACCOUNT)["status"], "Open")

    def test_not_while_money_waits_or_still_has_to_go_back(self):
        self.opened()
        row = self.arrived(ACCOUNT, 5000, "Somebody Else")["row"]
        self.assertFalse(self.back())
        self.tool.money_in.send_back(row, *LEADER)
        self.assertFalse(self.back())
        self.tool.money_in.was_sent_back(row, *HOLLIS)
        self.assertTrue(self.back())

    def test_no_money_and_no_request_goes_into_it_afterwards(self):
        self.opened()
        self.back()
        self.assertEqual(self.tool.money_in.check(ACCOUNT, pounds(5000), date(2027, 1, 4))["answer"], "no_open_account")
        with self.assertRaisesRegex(Exception, "account"):
            self.arrived(ACCOUNT, 5000, "Greyfold Pumps Ltd")
        with self.assertRaises(Exception):
            self.tool.money_in.choose_option(ACCOUNT, "Growth", "service")
        self.move(2027, 2, 1, 10)
        self.assertIsNone(self.tool.charges.for_month(ACCOUNT, 2027, 1))


class LockTest(DoorTest):
    def test_only_the_right_key_opens_it(self):
        self.approve()
        for key in ("", "wrong", KEY[:-1], "käse"):
            answer = self.door.post(AT, json=line(), headers={"Authorization": f"Bearer {key}".encode()})
            self.assertEqual(answer.status_code, 401)
        self.assertEqual(self.door.post(AT, json=line()).status_code, 401)
        self.assertEqual(self.sign_in("mlro").post(AT, json=line()).status_code, 401)
        self.assertIsNone(self.book.account(ACCOUNT))

    def test_only_the_agreed_form_is_taken(self):
        """A detail that nobody agreed on, such as the number of a pass, never comes in."""
        self.approve()
        fine = line()
        wrong = [fine | {"pass_number": 3}, {name: value for name, value in fine.items() if name != "option"}, [], None, "line", fine | {"opening": 0}, fine | {"opening": True}, fine | {"opening": "1"},
                 fine | {"application_id": "1"}, fine | {"client_id": "FW3001 "}, fine | {"product": "Bond"}, fine | {"option": "Risky"}, fine | {"opened_on": "tomorrow"}, fine | {"opened_on": "2027-01-05"},
                 fine | {"opening_charge": -1}, fine | {"opening_charge": "150"}, fine | {"client": fine["client"] | {"rating": "High"}}, fine | {"client": {}}, fine | {"people": []},
                 fine | {"people": [fine["people"][0] | {"note": "a"}]}, fine | {"client": fine["client"] | {"client_name": ""}}, fine | {"client": fine["client"] | {"email": 7}}]
        for body in wrong:
            with self.subTest(body=json.dumps(body)[:80]):
                self.assertEqual(self.ask(AT, body).status_code, 422)
        for body in ({}, {"application_id": APPLICATION}, {"application_id": APPLICATION, "opening": 1, "why": "a"}, [], None):
            self.assertEqual(self.ask(BACK, body).status_code, 422)
        self.assertEqual(self.door.post(AT, content=b"{", headers={"Authorization": f"Bearer {KEY}"}).status_code, 422)
        self.assertIsNone(self.book.account(ACCOUNT))

    def test_the_record_says_nothing_about_an_approval(self):
        self.assertEqual(self.make(), NOT_MADE)
        self.opened()
        for row in self.tool.record.entries():
            self.assertNotRegex(f"{row}".casefold(), "approv|aml|ap-0001")


class NoKeyTest(DoorTest):
    key = None

    def test_without_a_key_nothing_answers(self):
        self.approve()
        for key in ("", "None", KEY):
            self.assertEqual(self.ask(AT, line(), key).status_code, 401)
            self.assertEqual(self.door.get("/link/new-clients/cases/FW3001/answer", headers={"Authorization": f"Bearer {key}"}).status_code, 401)


class ClosedDoorTest(unittest.TestCase):
    def test_the_key_leaves_the_environment(self):
        with patch.dict(os.environ, {new_clients_door.KEY: KEY}):
            self.assertIsNone(new_clients_door.key_from_the_environment())  # the setting is "off"
            self.assertNotIn(new_clients_door.KEY, os.environ)

    def test_without_the_setting_or_a_long_key_there_is_no_door(self):
        for mode, key in (("off", KEY), ("practice", ""), ("on", "short"), ("on", None)):
            self.assertFalse(new_clients_door.is_open(mode, key))
        self.assertTrue(new_clients_door.is_open("practice", KEY))

    def test_on_github_the_setting_is_off(self):
        from app import model
        self.assertEqual(model.new_clients(), "off")


class RealApprovalTest(DoorTest):
    """With "on", the AML part itself is asked. A small program that answers takes its place."""
    mode = "on"

    def setUp(self):
        self.part = Part(self)
        self.approved = (200, json.dumps({"approved": [{"application_id": APPLICATION, "client_id": "FW3001"}]}))
        aml_joined(self)
        super().setUp()
        self.known()

    def open(self, **parts):
        super().open(**parts, aml=Link(self.part.port, AML_KEY))

    def known(self, stopped=(), known=("FW3001",)):
        self.part.link = (200, json.dumps({"stopped": [*stopped], "known": [*KNOWN, *known]}))

    def answer(self, status, text):
        self.part.answer = (status, {"Content-Type": "application/json"}, text.encode())

    def test_a_clear_yes_for_this_application_and_this_client(self):
        self.answer(*self.approved)
        self.assertEqual(self.make(application_id="AP-0002"), NOT_MADE)
        self.assertEqual(self.make(), MADE)
        asked = [one for one in self.part.asked if one[1] == "/aml-link/approved"]
        self.assertTrue(asked)
        self.assertTrue(all(body == b"" for *_, body in asked))  # the question names no client

    def test_anything_else_is_a_no(self):
        fine = {"application_id": APPLICATION, "client_id": "FW3001"}
        for status, text in ((404, "Not found"), (500, self.approved[1]), (200, "{"), *((200, json.dumps(one)) for one in ({}, [], None, {"approved": None}, {"approved": [fine, 1]},
                             {"approved": [{"application_id": APPLICATION}]}, {"approved": {"AP-0001": "FW3001"}}, {"approved": []}))):
            self.answer(status, text)
            self.assertEqual(self.make(), NOT_MADE)

    def test_the_aml_part_must_know_the_client_and_not_stop_it(self):
        self.answer(*self.approved)
        self.known(known=())
        self.assertEqual(self.make(), NOT_MADE)
        self.known(stopped=["FW3001"])
        self.assertEqual(self.make(), NOT_MADE)
        self.known()
        self.assertEqual(self.make(), MADE)

    # A case on its way to the AML part

    CASES = "/link/new-clients/cases"

    def pass_on(self, way, address, **more):
        return self.door.request(way, address, headers={"Authorization": f"Bearer {KEY}", "X-Person": "mlro", "Cookie": "a=b"} | more.pop("headers", {}), **more)

    def test_a_case_a_paper_and_the_answer_are_passed_on_as_they_are(self):
        self.answer(200, '{"taken": true}')
        case, before = {"application_id": APPLICATION, "client_id": "FW3001", "pass_number": 3}, self.files()
        self.assertEqual(self.pass_on("POST", self.CASES, json=case).json(), {"taken": True})
        self.pass_on("POST", f"{self.CASES}/FW3001/papers/FW3001-P02", content=b"%PDF-1", headers={"Content-Type": "application/pdf"})
        self.answer(200, '{"answer": "Phone the AML team", "pass_number": 3}')
        self.assertEqual(self.pass_on("GET", f"{self.CASES}/FW3001/answer").json(), {"answer": "Phone the AML team", "pass_number": 3})
        asked = [one for one in self.part.asked if "/new-clients/" in one[1]]
        self.assertEqual([(way, address) for way, address, *_ in asked], [("POST", "/aml-link/new-clients/cases"), ("POST", "/aml-link/new-clients/cases/FW3001/papers/FW3001-P02"),
                                                                         ("GET", "/aml-link/new-clients/cases/FW3001/answer")])
        self.assertEqual((json.loads(asked[0][3]), asked[1][3], asked[1][2]["content-type"]), (case, b"%PDF-1", "application/pdf"))
        for *_, headers, body in asked:
            self.assertEqual(headers["x-section-key"], AML_KEY)
            self.assertFalse({"x-person", "cookie", "authorization"} & set(headers))
        self.assertEqual(self.files(), before)  # nothing of it is saved

    def files(self):
        return {file.name: file.read_bytes() for file in self.folder.rglob("*") if file.is_file()}

    def test_only_the_agreed_answers_come_back(self):
        self.answer(404, "")
        self.assertEqual(self.pass_on("GET", f"{self.CASES}/FW3001/answer").status_code, 404)
        for status in (409, 413, 415, 422):  # refused for good. The number goes back, and the reason stays with the AML part
            self.answer(status, "a reason")
            answer = self.pass_on("POST", f"{self.CASES}/FW3001/papers/P1", content=b"a")
            self.assertEqual((answer.status_code, answer.text), (status, ""))
        for status in (201, 303, 401, 403, 500):
            self.answer(status, "a reason")
            answer = self.pass_on("GET", f"{self.CASES}/FW3001/answer")
            self.assertEqual((answer.status_code, answer.text), (503, ""))
        self.part.asked.clear()
        for address in ("/fw3001/answer", "/FW3001%2F..%2Fx/answer", "/FW3001/papers/a%3Fb"):
            self.assertIn(self.pass_on("GET" if "answer" in address else "POST", self.CASES + address).status_code, (404, 405))
        self.assertEqual(self.part.asked, [])
        self.part.close()
        self.assertEqual(self.pass_on("GET", f"{self.CASES}/FW3001/answer").status_code, 503)

    def test_a_paper_can_have_20_mb_and_no_more(self):
        self.answer(200, "{}")
        for size, expected in ((20 * 1024 * 1024, 200), (20 * 1024 * 1024 + 1, 413)):
            self.assertEqual(self.pass_on("POST", f"{self.CASES}/FW3001/papers/P1", content=b"a" * size).status_code, expected)

    def test_the_window_of_the_web_server_names_no_client(self):
        line_of = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:1", "GET", f"{self.CASES}/FW3001/answer", "1.1", 200), None)
        logging.getLogger("uvicorn.access").filter(line_of)
        self.assertNotIn("FW3001", line_of.getMessage())

    def test_not_on_the_list_of_stops_is_not_an_approval(self):
        self.answer(200, json.dumps({"approved": []}))
        self.assertEqual(self.make(), NOT_MADE)


class PracticeTest(DoorTest):
    def test_every_page_says_that_the_approvals_are_practice_answers(self):
        self.assertIn("The approvals of new clients are practice answers", words(self.sign_in("service").get("/")))


if __name__ == "__main__":
    unittest.main()
