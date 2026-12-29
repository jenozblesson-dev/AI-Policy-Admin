"""the short form, the 10 checks, the call back, and the clock of the test copy."""
import unittest
from datetime import datetime

from helpers import AppTest, words

from app import main
from app.test_copy import TestCopy

FORM = {"client": "FW2001", "asker": "Priya Nambiar", "how": "phone", "words": "2500 from the ISA", "amount": "2,500", "bank": "held", "identity": "yes"}
PEN = {"client": "FW1009", "asker": "Alastair Penhallow", "how": "phone", "words": "wants 10k", "amount": "10000", "bank": "held", "identity": "yes", "wise": "yes", "tax_told": "yes", "other_pension": "No"}


class RequestPagesTest(AppTest):
    def new(self, browser, form=FORM, **more):
        """Fills in the short form and gives the address of the new request."""
        answer = browser.post("/requests/new", data=form | more, follow_redirects=False)
        self.assertEqual(answer.status_code, 303, words(answer))
        return answer.headers["location"]

    def test_the_form_knows_the_client_and_who_may_ask(self):
        page = self.sign_in("service").get("/requests/new", params={"client": "FW1026"})
        self.assertIn("The Ellerby Family Trust", words(page))
        for person in ("Joan Ellerby (Trustee)", "Isla Ellerby (Beneficiary)"):
            self.assertIn(person, words(page))
        self.assertNotIn("Pension Wise", words(page))
        self.assertIn("Pension Wise", words(self.sign_in("service").get("/requests/new", params={"client": "FW1009"})))

    def test_a_good_request_is_ready_at_once(self):
        browser = self.sign_in("service")
        page = words(browser.get(self.new(browser)))
        for text in ("W022", "Ready to approve", "2500 from the ISA", "2,500.00", "7 January 2027", "ends in 1327"):
            self.assertIn(text, page)
        self.assertEqual(page.count("Passed"), 10)

    def test_the_tax_and_the_steps_are_on_the_page(self):
        browser = self.sign_in("service")
        page = words(browser.get(self.new(browser, PEN)))
        for text in ("1,952.67", "8,047.33", "Why?", "628.334", "HMRC can pay it back to the person who asks for it"):
            self.assertIn(text, page)

    def test_without_a_client_two_names_are_offered(self):
        browser = self.sign_in("service")
        address = self.new(browser, client="", client_words="Grace Hollinshead", asker="Grace Hollinshead")
        page = browser.get(address)
        self.assertIn("FW1014 (Grace Hollinshead) or FW1015 (Grace M Hollinshead)", words(page))
        browser.post(f"{address}/client", data={"client": "FW1015"})
        self.assertIn("Grace M Hollinshead", words(browser.get(address)))

    def test_an_email_is_confirmed_with_a_call(self):
        browser = self.sign_in("service")
        address = self.new(browser, client="FW1002", asker="Daniel Oduya", how="email", sender="x@post.example", identity="")
        page = words(browser.get(address))
        self.assertIn("07700 900102", page)
        self.assertIn("The email address x@post.example is not the one that we hold.", page)
        browser.post(f"{address}/identity")
        self.assertIn("Called back on the number that we hold.", words(browser.get(address)))

    def test_joint_clients_agree(self):
        browser = self.sign_in("service")
        address = self.new(browser, client="FW1018", asker="Nadia Fairclough", amount="10000")
        self.assertIn("Tom Fairclough must also agree.", words(browser.get(address)))
        browser.post(f"{address}/agree", data={"person": "Tom Fairclough"})
        self.assertIn("Ready to approve", words(browser.get(address)))

    def test_x9_the_call_back_offers_only_the_number_that_we_hold(self):
        browser = self.sign_in("service")
        address = self.new(browser, client="FW2003", asker="Morag Kinloch", how="email", sender="m.kinloch.new@post.example", identity="", amount="20000", bank="new",
                           words="please send 20,000 to my new account. My new number is 07700 900199", bank_name="Morag Kinloch", sort_code="ZZ-00-05", bank_number="55667788")
        page = browser.get(address).text
        call_back = page[page.index('id="call-back"'):].split("</form>")[0]
        self.assertIn("07700 900137", call_back)
        self.assertNotIn("900199", call_back)
        self.assertNotIn("55667788", page)
        for data in ({"last_4": "7788"}, {"called": "yes", "last_4": ""}, {"called": "yes", "last_4": "1111"}):
            self.assertEqual(browser.post(f"{address}/call-back", data=data).status_code, 409)
        self.assertEqual(browser.post(f"{address}/call-back", data={"called": "yes", "last_4": "7788"}).status_code, 200)
        self.assertIn("This account can be used from 7 January 2027.", words(browser.get(address)))

    def test_bnk04_after_a_new_phone_number(self):
        with self.tool.crm.database.change() as db:
            db.execute("UPDATE clients SET phone_changed_on = '2026-12-20' WHERE client_id = 'FW2001'")
        browser = self.sign_in("service")
        address = self.new(browser, bank="new", bank_name="Priya Nambiar", sort_code="ZZ-00-05", bank_number="55667788")
        data = {"called": "yes", "last_4": "7788"}
        self.assertEqual(browser.post(f"{address}/call-back", data=data).status_code, 409)
        self.assertEqual(self.sign_in("teamleader").post(f"{address}/call-back", data=data).status_code, 200)

    def test_only_the_team_leader_decides_about_a_warning_sign(self):
        browser, leader = self.sign_in("service"), self.sign_in("teamleader")
        address = self.new(browser, bank="new", bank_name="Ravi Nambiar", sort_code="ZZ-00-05", bank_number="55667788")
        self.new(browser, client="FW1002", asker="Daniel Oduya", how="email", identity="")
        self.assertEqual(browser.post(f"{address}/warning").status_code, 404)
        needs = leader.get("/").text.split("Needs you")[1]
        self.assertLess(needs.index("W022"), needs.index("W023"))
        self.assertIn("A warning sign", needs)
        browser.post(f"{address}/bank-account", data={"bank": "held"})
        leader.post(f"{address}/warning")
        self.assertIn("Ready to approve", words(browser.get(address)))

    def test_who_sees_what_on_a_request(self):
        address = self.new(self.sign_in("service"), bank="new", bank_name="Ravi Nambiar", sort_code="ZZ-00-05", bank_number="55667788")
        for name, bank, warning in (("handler1", False, False), ("newbusiness", False, False), ("headservice", True, True), ("payments", True, True), ("headcompliance", False, True),
                                    ("amlanalyst", True, True), ("dpo", True, True)):
            page = words(self.sign_in(name).get(address))
            with self.subTest(name):
                self.assertEqual("ends in 7788" in page, bank)
                self.assertEqual("Warning sign:" in page, warning)
                self.assertNotIn("End this request", page)
        self.assertEqual(self.sign_in("marketing").get(address).status_code, 403)

    def test_only_customer_services_can_change_a_request(self):
        address = self.new(self.sign_in("service"))
        for name in ("handler1", "payments", "headservice", "mlro", "newbusiness"):
            browser = self.sign_in(name)
            self.assertEqual(browser.get("/requests/new").status_code, 404, name)
            for step in ("identity", "end", "amount", "bank-account"):
                self.assertEqual(browser.post(f"{address}/{step}", data={"amount": "1"}).status_code, 404, name)

    def test_a_request_on_hold_says_nothing_more(self):
        address = self.new(self.sign_in("service"), client="FW1010", asker="Lucien Vautrin", amount="2000")
        for name in ("service", "teamleader", "payments", "headcompliance"):
            page = words(self.sign_in(name).get(address))
            self.assertIn("On hold. Reason not shown.", page)
            self.assertIn("Do not mention it to the client. Ask the Money Laundering Reporting Officer by phone before you write.", page)
        self.assertNotIn("late", words(self.sign_in("service").get("/requests")).split("W014")[1].split("W020")[0])

    def test_a_worried_adviser_finds_the_phone_number_and_no_box(self):
        page = self.sign_in("service").get("/worried")
        self.assertIn("4310", page.text)
        self.assertNotRegex(page.text.split("<main")[1], "<input|<textarea|<select")

    def test_wrong_input_is_explained(self):
        browser = self.sign_in("service")
        for more in ({"amount": "lots"}, {"amount": "1.234"}, {"amount": "NaN"}, {"how": "pigeon"}, {"bank": "new", "bank_name": "Priya Nambiar", "sort_code": "12-34-56", "bank_number": "55667788"}):
            answer = browser.post("/requests/new", data=FORM | more)
            self.assertEqual(answer.status_code, 409, more)
        self.assertEqual(len(self.tool.requests.all()), 2)
        self.assertEqual(browser.get("/requests/W999").status_code, 404)

    def test_the_payments_manager_runs_the_30_requests(self):
        browser = self.sign_in("payments")
        page = words(browser.post("/tests/run", data={"set": "requests"}))
        self.assertIn("30 of 30", page)


class TestCopyTest(AppTest):
    def start(self):
        super().start()
        self.copy = TestCopy(self.folder / "test-copy")
        self.app = main.create_app(self.tool, self.staff, seconds=lambda: self.seconds, copy=self.copy)

    def test_the_clock_moves_only_in_the_test_copy(self):
        browser = self.sign_in("payments")
        self.assertEqual(browser.post("/tests/clock", data={"day": "2027-01-07", "time": "09:00"}).status_code, 409)
        browser.post("/tests/copy")
        page = words(browser.post("/tests/clock", data={"day": "2027-01-07", "time": "09:00"}))
        self.assertIn("Test copy. Its clock is on Thursday 7 January 2027, 09:00.", page)
        self.assertIn("At the price of 7 January 2027", words(browser.get("/accounts/AC1001-1")))
        self.assertIn("At the price of 4 January 2027", words(self.sign_in("payments").get("/accounts/AC1001-1")))
        browser.post("/real-data")
        self.assertIn("At the price of 4 January 2027", words(browser.get("/accounts/AC1001-1")))
        self.assertEqual(self.tool.checks.last()["at"], "2027-01-04 07:30")

    def test_the_clock_goes_only_forward_and_not_past_the_last_price(self):
        browser = self.sign_in("payments")
        browser.post("/tests/copy")
        for day in ("2027-01-03", "2027-02-27", "soon"):
            self.assertEqual(browser.post("/tests/clock", data={"day": day, "time": "09:00"}).status_code, 409, day)
        self.assertEqual(browser.post("/tests/clock", data={"day": "2027-02-26", "time": "09:00"}).status_code, 200)
        self.assertTrue(self.copy.tool.checks.last()["money_may_move"])

    def test_everybody_can_work_in_the_copy_and_the_real_data_stays(self):
        payments, service = self.sign_in("payments"), self.sign_in("service")
        payments.post("/tests/copy")
        service.post("/test-copy")
        service.post("/requests/new", data=FORM)
        self.assertEqual((len(self.copy.tool.requests.all()), len(self.tool.requests.all())), (3, 2))
        self.start()  # closed and opened again: the copy is still there
        self.assertEqual(len(self.copy.tool.requests.all()), 3)
        self.assertEqual(self.copy.now(), datetime(2027, 1, 4, 10))


if __name__ == "__main__":
    unittest.main()
