"""approvals, the payments list, stops and the emergency switch."""
import re
import unittest
from datetime import datetime

from helpers import AppTest, words
from test_payments import PR02, PR05, PR11

from app.book import Line


class PaymentPagesTest(AppTest):
    def enter(self, start, who="service", **more):
        number = self.tool.requests.enter(who, **(start | more))
        return number, f"/requests/{number}"

    def approve(self, browser, address):
        """Presses the button on the page, with what the page holds."""
        page = browser.get(address).text
        form = page[page.index(f'action="{address}/approve"'):].split("</form>")[0]
        return browser.post(f"{address}/approve", data=dict(re.findall(r'name="(\w+)" value="([^"]*)"', form)))

    def test_app03_the_approver_sees_everything_on_one_page(self):
        self.enter(PR05)
        page = words(self.sign_in("teamleader").get("/approvals"))
        for text in ("10k", "The 10 checks", "8,047.33", "1,952.67", "Why?", "628.334", "Approve", "Refuse"):
            self.assertIn(text, page)

    def test_from_the_approval_to_paid(self):
        number, address = self.enter(PR02)
        leader, payments = self.sign_in("teamleader"), self.sign_in("payments")
        self.assertIn("With Payments", words(self.approve(leader, address)))
        page = words(payments.get("/payments"))
        for text in ("P-0001", "Priya Nambiar", "2,500.00", "teamleader", self.tool.payments.one("P-0001")["full_number"]):
            self.assertIn(text, page)
        payments.post("/payments/P-0001/sent")
        self.assertIn("Paid", words(self.sign_in("service").get(address)))
        self.assertEqual(payments.post("/payments/P-0001/sent").status_code, 409)
        self.assertIn("Withdrawal, 2,500.00 pounds", words(self.sign_in("service").get("/accounts/AC2001-1")))

    def test_who_can_approve_sees_the_button(self):
        _, address = self.enter(PR02)
        for name, sees in (("teamleader", True), ("headservice", True), ("payments", False), ("service", False), ("headcompliance", False), ("mlro", False)):
            self.assertEqual(f'action="{address}/approve"' in self.sign_in(name).get(address).text, sees, name)
        for name in ("service", "newbusiness", "mlro", "clientcare"):
            self.assertEqual(self.sign_in(name).post(f"{address}/approve").status_code, 404, name)
            self.assertEqual(self.sign_in(name).get("/approvals").status_code, 404, name)

    def test_x10_on_the_page(self):
        _, address = self.enter(PR02, who="teamleader")
        page = self.sign_in("teamleader").get(address)
        self.assertIn("You entered or confirmed this request, so another person must approve it.", words(page))
        self.assertNotIn(f'action="{address}/approve"', page.text)
        head = self.sign_in("headservice")
        self.assertIn("W022", head.get("/").text.split("Needs you")[1])
        self.assertIn("With Payments", words(self.approve(head, address)))

    def test_the_head_of_service_says_that_the_team_leader_is_away(self):
        _, address = self.enter(PR02)
        head = self.sign_in("headservice")
        self.assertNotIn("W022", head.get("/").text.split("Needs you")[1])
        self.assertEqual(head.post(f"{address}/approve").status_code, 409)
        self.assertEqual(head.post(f"{address}/approve", data={"away": "yes"}).status_code, 200)
        self.assertIn("With Payments", words(head.get(address)))

    def test_x12_needs_you_on_the_first_day(self):
        self.assertRegex(words(self.sign_in("payments").get("/")), r"Needs you .*W020, .*7 working days late")
        self.assertIn("has waited for the second approval since 15 December 2026", words(self.sign_in("headservice").get("/")))
        page = words(self.sign_in("payments").get("/approvals"))
        for text in ("W020", "Document 11", "document 23", "25,000", "50,000"):
            self.assertIn(text, page)
        self.assertNotIn("W0", words(self.sign_in("teamleader").get("/")).split("Needs you")[1])

    def test_refuse_and_ask_again(self):
        _, address = self.enter(PR02)
        leader, service = self.sign_in("teamleader"), self.sign_in("service")
        self.assertEqual(leader.post(f"{address}/refuse", data={"why": ""}).status_code, 409)
        leader.post(f"{address}/refuse", data={"why": "Ask Priya which amount is right"})
        self.assertIn("W022", service.get("/").text.split("Needs you")[1])
        self.assertIn("Ask Priya which amount is right", words(service.get(address)))
        service.post(f"{address}/again")
        self.assertIn("Ready to approve", words(service.get(address)))

    def test_the_amount_can_be_changed_until_the_last_approval_and_cancelled_after_it(self):
        _, address = self.enter(PR02)
        leader, service = self.sign_in("teamleader"), self.sign_in("service")
        self.assertIn(f'action="{address}/amount"', service.get(address).text)
        self.approve(leader, address)
        self.assertNotIn(f'action="{address}/amount"', service.get(address).text)
        self.assertEqual(service.post("/payments/P-0001/cancel", data={"why": "x"}).status_code, 404)
        leader.post("/payments/P-0001/cancel", data={"why": "Priya wants 2,600"})
        page = words(service.get(address))
        self.assertIn("Priya wants 2,600", page)
        self.assertIn("P-0001 Cancelled", page)

    def test_only_payments_sees_the_list_and_the_full_number(self):
        _, address = self.enter(PR02)
        self.approve(self.sign_in("teamleader"), address)
        full = self.tool.payments.one("P-0001")["full_number"]
        for name in ("service", "teamleader", "headservice", "headcompliance", "mlro", "dpo", "newbusiness", "handler1", "clientcare"):
            browser = self.sign_in(name)
            self.assertEqual(browser.get("/payments").status_code, 404, name)
            self.assertEqual(browser.post("/payments/P-0001/sent").status_code, 404, name)
            self.assertNotIn(full, browser.get(address).text, name)
        self.assertNotIn(full, self.sign_in("payments").get(address).text)

    def test_x3_a_task_for_customer_services_when_it_came_back(self):
        _, address = self.enter(PR05)
        self.approve(self.sign_in("teamleader"), address)
        payments, service = self.sign_in("payments"), self.sign_in("service")
        payments.post("/payments/P-0001/sent")
        payments.post("/payments/P-0001/came-back")
        self.assertRegex(words(service.get("/")), r"W022, .*came back")
        page = words(service.get(address))
        self.assertIn("P-0001 Came back", page)
        service.post(f"{address}/bank-account", data={"bank_name": "A Penhallow", "sort_code": "ZZ-00-07", "bank_number": "30481234"})
        self.assertIn("ask for the full name", words(service.get(address)))
        self.assertEqual(service.post(f"{address}/call-back", data={"called": "yes", "last_4": "1234"}).status_code, 409)
        service.post(f"{address}/call-back", data={"called": "yes", "last_4": "1234", "whose": "own"})
        self.assertIn("Waiting before the first payment".lower(), words(service.get(address)).lower())
        self.approve(self.sign_in("teamleader"), address)
        self.assertIn("P-0002", words(payments.get("/payments")))
        self.assertIn("7 January 2027", words(payments.get("/payments")))

    def test_b9_the_account_belongs_to_somebody_else(self):
        _, address = self.enter(PR05, new_bank_account=("A Penhallow", "ZZ-00-07", "30481234"))
        service = self.sign_in("service")
        service.post(f"{address}/call-back", data={"called": "yes", "last_4": "1234", "whose": "other"})
        self.assertIn("belongs to somebody else", words(service.get(address)))
        self.assertIn("A warning sign", words(self.sign_in("teamleader").get("/")))

    def test_pen05_the_task_and_the_mark(self):
        self.now = datetime(2027, 1, 18, 10)
        self.tool.run()
        _, address = self.enter(PR05)
        self.approve(self.sign_in("teamleader"), address)
        self.sign_in("payments").post("/payments/P-0001/sent")
        service = self.sign_in("service")
        self.assertRegex(words(service.get("/")), r"Alastair Penhallow .*by 17 February 2027")
        self.assertIn("10,000 pounds a year", words(service.get("/accounts/AC1009-1")))
        service.post("/accounts/AC1009-1/statement")
        self.assertNotIn("17 February 2027", words(service.get("/")))

    def test_every_movement_has_its_why(self):
        _, address = self.enter(PR05)
        self.approve(self.sign_in("teamleader"), address)
        page = self.sign_in("service").get("/accounts/AC1009-1").text.split("<h2>Movements</h2>")[1]
        self.assertEqual(page.count("Units sold"), 1)
        self.assertGreaterEqual(page.count("Why?"), 3)
        self.assertIn("628.334", page)

    def test_everything_shows_the_amount_of_each_approval(self):
        """The value moves with the price. So the page of the second approval names the amount on the day of the first one."""
        number, address = self.enter(PR11, client_id="FW1006", asker=self.tool.crm.client("FW1006")["main_contact"])
        self.approve(self.sign_in("teamleader"), address)
        self.assertIn("240,402.85 pounds on that day", words(self.sign_in("payments").get(address)))
        with self.tool.database.change() as db:
            self.tool.book.write(db, self.now, "Money in", "Test", [Line("AC1006-1", "cash", 1), Line("AC1006-1", "outside", -1)])
        self.assertIn("does not count any more", words(self.sign_in("payments").get(address)))

    # Stops

    def test_x24_and_x25_a_stop_from_the_page(self):
        _, address = self.enter(PR02)
        self.approve(self.sign_in("teamleader"), address)
        service, payments, mlro = self.sign_in("service"), self.sign_in("payments"), self.sign_in("mlro")
        account = "/accounts/AC2001-1"
        before = [browser.get(account).text for browser in (service, payments)]
        page = mlro.post("/stops", data={"client": "FW2001", "payments": "stopped"})
        self.assertIn("FW2001", words(page))
        self.assertEqual([browser.get(account).text for browser in (service, payments)], before)
        self.assertIn("On hold. Reason not shown.", words(service.get(address)))
        self.assertNotIn("/payments/P-0001/sent", payments.get("/payments").text)
        self.assertEqual(payments.post("/payments/P-0001/sent").status_code, 409)
        self.sign_in("senioraml").post("/stops", data={"client": "FW2001", "payments": "released"})
        self.assertIn("/payments/P-0001/sent", payments.get("/payments").text)

    def test_x25_a_late_request_stays_late_after_a_stop(self):
        """A "late" that disappears would be a sign. FW2003's W020 is 7 working days late."""
        readers = [self.sign_in(name) for name in ("service", "payments", "teamleader", "headservice")]
        before = [browser.get("/accounts/AC2003-1").text for browser in readers]
        self.assertIn("Waiting for the second approval. 7 working days late. Open the request before you talk to the client about it.", words(before[0]))
        self.sign_in("mlro").post("/stops", data={"client": "FW2003", "payments": "stopped"})
        self.assertEqual([browser.get("/accounts/AC2003-1").text for browser in readers], before)
        self.assertNotIn("late", words(readers[0].get("/requests")).split("W020")[1].split("Made-up")[0])

    def test_x25_two_requests_of_a_stopped_client(self):
        """The second one does not fit beside the first. This must not change with the stop either."""
        self.enter(PR02, amount=30000)
        self.enter(PR02, amount=30001)
        service = self.sign_in("service")
        before = service.get("/accounts/AC2001-1").text
        self.assertIn("Needs Customer Services", before)
        self.sign_in("mlro").post("/stops", data={"client": "FW2001", "payments": "stopped"})
        self.assertEqual(service.get("/accounts/AC2001-1").text, before)

    def test_only_w014_shows_on_hold_on_the_account_page(self):
        self.assertIn("On hold. Reason not shown. Open the request before you talk to the client about it.", words(self.sign_in("service").get("/accounts/AC1010-1")))

    def test_stp02_no_place_for_a_reason(self):
        page = self.sign_in("mlro").get("/stops")
        self.assertIn("FW1010", words(page))
        self.assertIn("W014", words(page))
        self.assertNotIn("<textarea", page.text)
        self.assertEqual(set(re.findall(r'name="(\w+)"', page.text.split("<main")[1])), {"client", "payments", "charges"})

    def test_who_sees_the_stops(self):
        reader = self.sign_in("amlanalyst")
        self.assertIn("FW1010", words(reader.get("/stops")))
        self.assertNotIn("<form", reader.get("/stops").text.split("<main")[1])
        self.assertEqual(reader.post("/stops", data={"client": "FW2001", "payments": "stopped"}).status_code, 404)
        for name in ("service", "teamleader", "headservice", "payments", "headcompliance", "dpo", "newbusiness"):
            browser = self.sign_in(name)
            self.assertEqual((browser.get("/stops").status_code, browser.post("/stops", data={"client": "FW2001", "payments": "stopped"}).status_code), (404, 404), name)
            self.assertNotIn('href="/stops"', browser.get("/").text)

    # The emergency switch and prices

    def test_x32_the_switch(self):
        _, address = self.enter(PR02)
        self.approve(self.sign_in("teamleader"), address)
        payments, head = self.sign_in("payments"), self.sign_in("headservice")
        payments.post("/switches/money", data={"turn": "off"})
        self.assertIn("All money that leaves is stopped", words(head.get("/")))
        self.assertEqual(payments.post("/payments/P-0001/sent").status_code, 409)
        page = words(payments.get("/payments"))
        self.assertEqual((page.count("All money that leaves is stopped"), "On hold" in page, "Ready to send: 1" in page), (1, False, True))
        self.assertEqual(payments.post("/switches/money", data={"turn": "on"}).status_code, 409)
        payments.post("/switches/money", data={"turn": "on", "reason": "It was a test"})
        self.assertEqual(payments.post("/payments/P-0001/sent").status_code, 409)
        self.assertIn("It was a test", words(head.get("/done")))
        head.post("/switches/money", data={"turn": "on"})
        self.assertEqual(payments.post("/payments/P-0001/sent").status_code, 200)
        self.assertEqual(self.sign_in("teamleader").post("/switches/money", data={"turn": "off"}).status_code, 409)
        self.assertEqual(self.sign_in("service").get("/done").status_code, 404)

    def test_payments_checks_a_price_on_the_page(self):
        with self.tool.database.change() as db:
            db.execute("UPDATE prices SET used = 0, reason = 'It moved by 12.0% from 2.0 pounds.' WHERE option = 'Growth' AND day = '2027-01-04'")
        payments = self.sign_in("payments")
        self.assertIn("Growth", payments.get("/").text.split("Needs you")[1])
        self.assertIn("It moved by 12.0%", words(payments.get("/payments")))
        payments.post("/payments/price", data={"option": "Growth", "right": "yes"})
        self.assertEqual(self.tool.prices.to_check(self.now.date()), [])

    def test_req12_worried(self):
        page = self.sign_in("service").get("/worried")
        self.assertIn("extension 4310", words(page))
        self.assertNotRegex(page.text.split("<main")[1], "<textarea|<input")

    def test_the_new_pages_hold_nothing_from_outside_and_no_code_from_a_record(self):
        _, address = self.enter(PR02, words="<script>alert(1)</script>")
        self.approve(self.sign_in("teamleader"), address)
        self.sign_in("teamleader").post("/payments/P-0001/cancel", data={"why": "<script>alert(1)</script>"})
        for name, page in (("teamleader", address), ("payments", "/payments"), ("mlro", "/stops"), ("payments", "/done"), ("teamleader", "/approvals")):
            text = self.sign_in(name).get(page).text
            self.assertNotRegex(text, r"<script(?! src=\"/static/(staff|explain)\.js\" defer>)")  # only our own small ones
            self.assertNotRegex(text, r"https?://")


if __name__ == "__main__":
    unittest.main()
