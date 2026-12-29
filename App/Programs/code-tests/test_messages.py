"""the four messages to clients, the 5 send checks, second checks and the switches of the team leader."""
import re
import unittest
from unittest.mock import patch

from helpers import AppTest, new_values, pounds, words
from test_payments import HEAD, HOLLIS, LEADER, PR02, PR05, PR12, PaymentTest

from app.jobs import ALONE, MESSAGES, READING, SECOND_CHECK, SWITCH
from app.messages import BY_A_PERSON, KINDS_OF_WRONG, NOT_NEEDED, SENT, WAITS
from app.requests import PAID
from app.rules import VERSION

PR18 = {"client_id": "FW1010", "asker": "Lucien Vautrin", "words": "2000", "amount": pounds(2000), "identity_passed": True}
SERVICE = ("service", "Customer Services adviser")
ON_HOLD = "On hold. Reason not shown."


class MessageTest(PaymentTest):
    def setUp(self):
        super().setUp()
        self.messages = self.tool.messages

    def start(self, **parts):
        super().start(**parts)
        self.messages = self.tool.messages

    def of(self, request, kind=None):
        return [row for row in self.messages.all(request=request) if kind in (None, row["kind"])]

    def one(self, request, kind):
        found, = self.of(request, kind)
        return found

    def crm(self, order, *values):
        with self.tool.crm.database.change() as db:
            db.execute(order, values)


class FourMessagesTest(MessageTest):
    def test_n1_names_the_amount_the_product_and_the_days(self):
        message = self.one(self.enter(PR02), "N1")
        self.assertEqual((message["state"], message["address"]), (SENT, self.tool.crm.client("FW2001")["email"]))
        for part in ("Dear Priya Nambiar", "2,500.00 pounds", "Stocks and Shares ISA", "within 3 working days", "We may call you", "This message was sent automatically. To speak to a person, call Customer Services."):
            self.assertIn(part, message["words"])

    def test_n1_waits_for_an_amount_and_n2_asks_for_it(self):
        number = self.enter(PR02, amount=None)
        self.assertEqual([row["kind"] for row in self.of(number)], ["N2"])
        self.assertIn("the amount that you would like to take out", self.one(number, "N2")["words"])
        self.requests.set_amount(number, "service", pounds(100))
        self.assertEqual([row["kind"] for row in self.of(number)], ["N2", "N1"])
        self.assertIn("100.00 pounds", self.one(number, "N1")["words"])

    def test_n1_for_everything_and_never_for_two_amounts(self):
        self.assertIn("everything in the account", self.one(self.enter(PR02, amount=None, everything=True), "N1")["words"])
        self.assertEqual(self.of(self.enter(PR02, second_amount=pounds(15000))), [])

    def test_n1_with_a_new_bank_account_names_the_longer_time(self):
        number = self.enter(PR12)
        self.assertIn("within 8 working days", self.one(number, "N1")["words"])
        self.assertIn("ends in 1234", self.one(number, "N3")["words"])
        self.assertIn("If you did not ask for this, call us", self.one(number, "N3")["words"])
        self.assertNotIn("30481234", "".join(row["words"] for row in self.messages.all()))

    def test_n1_after_the_client_is_known(self):
        number = self.enter(PR02, client_id=None, client_words="somebody", identity_passed=False)
        self.assertEqual(self.of(number), [])
        self.requests.choose_client(number, "service", "FW2001")
        self.assertEqual(self.one(number, "N1")["client_id"], "FW2001")

    def test_n3_goes_only_to_the_details_that_we_held_before(self):
        """MSG-03 and PR-23."""
        self.crm("UPDATE clients SET email_changed_on = '2027-01-02', email_before = 'old@mail.example', email = 'new@post.example' WHERE client_id = 'FW2003'")
        number = self.enter({"client_id": "FW2003", "asker": "Morag Kinloch", "how": "email", "sender": "m.kinloch.new@post.example", "words": "20,000 to my new account", "amount": pounds(20000),
                             "new_bank_account": ("Morag Kinloch", "ZZ-00-07", "55667788")})
        self.assertEqual((self.one(number, "N3")["state"], self.one(number, "N3")["address"]), (SENT, "old@mail.example"))
        self.assertEqual(self.one(number, "N1")["state"], WAITS)
        self.assertEqual({row["address"] for row in self.messages.all() if row["state"] == SENT} & {"new@post.example", "m.kinloch.new@post.example"}, set())

    def test_no_n3_for_an_account_that_was_refused(self):
        number = self.enter(PR02, new_bank_account=("Arjun Somebody", "ZZ-00-07", "55667788"))
        self.assertEqual(self.of(number, "N3"), [])

    def test_n4_after_the_payment_was_sent(self):
        number, payment = self.approved(PR05)
        self.assertEqual(self.of(number, "N4"), [])
        self.payments.sent(payment, "payments")
        message = self.one(number, "N4")
        self.assertEqual(message["state"], SENT)
        for part in ("8,047.33 pounds", "ends in", "4 January 2027", "1,952.67 pounds of tax", "HMRC", "Claim a tax refund on your pension"):
            self.assertIn(part, message["words"])

    def test_n4_without_tax(self):
        number, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        self.assertNotIn("HMRC", self.one(number, "N4")["words"])

    def test_nothing_for_our_own_mistake_until_it_is_paid(self):
        mistake = next(row["number"] for row in self.tool.mistakes.all() if row["client_id"] == "FW1018")
        self.tool.mistakes.say_yes(mistake, "service")
        self.tool.run()
        self.assertEqual(self.of("W022"), [])
        self.payments.sent(self.approvals.approve("W022", *LEADER), "payments")
        self.assertEqual([row["kind"] for row in self.of("W022")], ["N4"])

    def test_old_requests_get_no_message_and_a_repeat_changes_nothing(self):
        number = self.enter(PR02)
        before = self.messages.all()
        self.tool.run()
        self.messages.look()
        self.assertEqual(self.messages.all(), before)
        self.assertEqual({row["request"] for row in before}, {number})

    def test_a_message_that_was_missed_is_made_by_the_next_run(self):
        with patch.object(type(self.messages), "about"):
            number = self.enter(PR02)
        self.assertEqual(self.of(number), [])
        self.tool.run()
        self.assertEqual(self.one(number, "N1")["state"], SENT)

    def test_msg02_a_stop_changes_no_word(self):
        """PR-02 and PR-18: only the name, the amount, the product and the days differ."""
        def plain(message, name):
            return re.sub(r"[\d,.]+ pounds", "AMOUNT", message["words"].replace(name, "NAME")).replace(self.book.accounts(client_id=message["client_id"])[0]["product"], "PRODUCT").replace(re.search(r"within (\d+)", message["words"])[0], "DAYS")
        one, two = self.one(self.enter(PR02), "N1"), self.one(self.enter(PR18), "N1")
        self.assertEqual(plain(one, "Priya Nambiar"), plain(two, "Lucien Vautrin"))
        self.assertEqual((one["state"], two["state"]), (SENT, SENT))
        self.assertEqual(len(self.of(two["request"])), 1)

    def test_x41_each_n1_names_its_own_number_of_days(self):
        with new_values("2027-02-01", days_isa=2):
            self.move(2027, 1, 29, 10)
            old = self.enter(PR02)
            self.move(2027, 2, 1, 10)
            new = self.enter(PR02, amount=pounds(2400))
            self.assertIn("within 3 working days", self.one(old, "N1")["words"])
            self.assertIn("within 2 working days", self.one(new, "N1")["words"])

    def test_n1_takes_the_extra_days_of_the_day_on_which_the_client_asked(self):
        with new_values("2027-02-01", extra_days_new_bank_account=7):
            self.move(2027, 1, 29, 10)
            number = self.enter(PR12, amount=None)
            self.move(2027, 2, 1, 10)
            self.requests.set_amount(number, "service", pounds(100))
            self.assertIn("within 8 working days", self.one(number, "N1")["words"])


class SendChecksTest(MessageTest):
    """X31: each check is broken in turn."""
    def waits(self, number, kind, reason):
        message = self.one(number, kind)
        self.assertEqual(message["state"], WAITS)
        self.assertIn(reason, message["why"])
        self.assertEqual([line for line in self.tool.jobs.lines(kind=ALONE) if message["number"] in line["about"]], [])

    def test_check_1_a_second_message_of_the_same_kind(self):
        number = self.enter(PR02, amount=None)
        with self.tool.database.change() as db:
            db.execute("UPDATE messages SET key = 'N2 about something else' WHERE request = ?", [number])
        self.messages.look()
        first, second = self.of(number, "N2")
        self.assertEqual((first["state"], second["state"]), (SENT, WAITS))
        self.assertIn("before", second["why"])

    def test_check_1_counts_n3_for_each_bank_account(self):
        """Each new account gives its own warning at once. The same account a second time waits."""
        number = self.enter(PR12)
        self.requests.set_new_bank_account(number, "service", "Peter Wanjala", "ZZ-00-07", "30489999")
        self.requests.set_new_bank_account(number, "service", "Peter Wanjala", "ZZ-00-07", "3048 9999")
        self.assertEqual([(row["state"], re.search(r"ends in (\d+)", row["words"])[1]) for row in self.of(number, "N3")], [(SENT, "1234"), (SENT, "9999"), (WAITS, "9999")])

    def test_check_1_a_second_n3_still_passes_the_other_checks(self):
        number = self.enter(PR12)
        self.crm("INSERT INTO support_notes (client_id, what_we_do, confirmed) VALUES ('FW1013', 'Call instead of writing', 0)")
        self.requests.set_new_bank_account(number, "service", "Peter Wanjala", "ZZ-00-07", "30489999")
        second = self.of(number, "N3")[-1]
        self.assertEqual((second["state"], "Call instead" in second["why"]), (WAITS, True))

    def test_check_2_new_contact_details(self):
        self.crm("UPDATE clients SET phone_changed_on = '2026-12-20', phone_before = '1' WHERE client_id = 'FW2001'")
        self.waits(self.enter(PR02), "N1", "contact details")

    def test_check_2_no_address(self):
        self.crm("UPDATE clients SET email = NULL WHERE client_id = 'FW2001'")
        self.waits(self.enter(PR02), "N1", "no email address")

    def test_check_3_a_support_need(self):
        self.crm("INSERT INTO support_notes (client_id, what_we_do, confirmed) VALUES ('FW2001', 'Call instead of writing', 0)")
        self.waits(self.enter(PR02), "N1", "Call instead of writing")

    def test_check_3_letters_are_paused(self):
        self.crm("UPDATE clients SET letters_paused_until = '2027-01-04' WHERE client_id = 'FW2001'")
        self.waits(self.enter(PR02), "N1", "pause")

    def test_check_3_large_print_is_made_in_large_print(self):
        number = self.enter({"client_id": "FW2002", "asker": "Leonard Ashcombe", "words": "1500", "amount": pounds(1500), "identity_passed": True, "wise": True, "tax_told": True, "other_pension": "No"})
        self.assertEqual((self.one(number, "N1")["state"], self.one(number, "N1")["made_as"]), (SENT, "Letter in large print"))
        self.assertEqual(self.one(self.enter(PR02), "N1")["made_as"], "Email")

    def test_check_4_a_warning_sign_and_n3_goes_out_anyway(self):
        number = self.enter(PR12, warning="In a hurry")
        self.waits(number, "N1", "warning sign")
        self.assertEqual(self.one(number, "N3")["state"], SENT)

    def test_check_4_a_permission_that_nobody_checked(self):
        self.crm("INSERT INTO permissions (client_id, full_name, kind, confirmed) VALUES ('FW2001', 'Ravi Nambiar', 'Power of attorney', 0)")
        self.waits(self.enter(PR02), "N1", "permission")

    def test_check_5_on_hold_and_n1_goes_out_anyway(self):
        number = self.enter(PR18, amount=None)
        self.waits(number, "N2", ON_HOLD)
        self.assertEqual(self.one(self.enter(PR18), "N1")["state"], SENT)

    def test_check_5_asks_the_stage_of_the_request(self):
        """A stop that came after the payment was sent changes nothing, because the request still shows "Paid"."""
        number, payment = self.approved(PR02)
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        with patch.object(type(self.tool.payments), "on_hold", return_value=None):
            self.payments.sent(payment, "payments")
        self.assertEqual((self.requests.stage(self.requests.one(number)), self.one(number, "N4")["state"]), (PAID, SENT))

    def test_a_stop_after_the_payment_leaves_a_waiting_n4_as_it_is(self):
        self.crm("UPDATE clients SET email = NULL WHERE client_id = 'FW2001'")
        number, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        row = self.one(number, "N4")["row"]
        self.tool.stops.set("FW2001", "mlro", payments=True, charges=False)
        self.assertFalse(self.messages.on_hold(self.messages.one(row)))
        self.messages.by_a_person(row, "service")
        self.assertEqual(self.messages.one(row)["state"], BY_A_PERSON)

    def test_a_person_sends_it_or_not(self):
        self.crm("UPDATE clients SET email = NULL WHERE client_id = 'FW2001'")
        one, two = (self.one(self.enter(PR02, amount=pounds(amount)), "N1")["row"] for amount in (100, 200))
        self.messages.by_a_person(one, "service")
        self.messages.not_needed(two, "service")
        self.assertEqual([self.messages.one(row)["state"] for row in (one, two)], [BY_A_PERSON, NOT_NEEDED])
        self.refused("already done", self.messages.by_a_person, one, "service")

    def test_nobody_writes_while_the_request_is_on_hold(self):
        row = self.one(self.enter(PR18, amount=None), "N2")["row"]
        self.refused(ON_HOLD, self.messages.by_a_person, row, "service")
        self.tool.stops.set("FW1010", "mlro", payments=False, charges=False)
        self.messages.by_a_person(row, "service")


class SwitchesAndSecondChecksTest(MessageTest):
    def test_x32_messages_are_off(self):
        self.refused("Only the Customer Services team leader", self.tool.switches.turn_off, MESSAGES, *SERVICE)
        self.tool.switches.turn_off(MESSAGES, *LEADER)
        number = self.enter(PR02)
        self.assertEqual(self.one(number, "N1")["state"], WAITS)
        self.assertIn("switched off", self.one(number, "N1")["why"])
        self.assertNotIn("sent automatically", self.one(number, "N1")["words"])
        self.assertTrue(self.one(number, "N1")["words"].endswith("\n\nTo speak to a person, call Customer Services."))
        self.refused("Only the Customer Services team leader", self.tool.switches.turn_on, MESSAGES, *SERVICE, "It was a test")
        self.refused("Choose the reason", self.tool.switches.turn_on, MESSAGES, *LEADER, None)
        self.tool.switches.turn_on(MESSAGES, *LEADER, "It was a test")
        self.refused("already done", self.tool.switches.turn_on, MESSAGES, *LEADER, "It was a test")
        self.assertEqual(self.one(number, "N1")["state"], WAITS)
        self.assertEqual(self.one(self.enter(PR02, amount=pounds(3)), "N1")["state"], SENT)
        self.assertEqual([(line["lines"]["Turned"], line["lines"]["Who"], line["lines"]["Reason"]) for line in self.tool.jobs.lines(kind=SWITCH)], [("off", "teamleader", None), ("on", "teamleader", "It was a test")])

    def test_the_money_switch_is_not_the_team_leaders(self):
        self.refused("Only", self.tool.switches.turn_off, READING, *HOLLIS)
        self.refused("Only", self.tool.switches.turn_off, MESSAGES, *HEAD)
        self.tool.switches.turn_off(READING, *LEADER)
        self.assertEqual((self.tool.jobs.may_work("ADM-1"), self.tool.jobs.may_work("ADM-2"), self.tool.switches.money_is_stopped()), (False, True, False))

    def six(self):
        for amount in range(1, 7):
            self.enter(PR02, amount=pounds(amount))
        return self.messages.all()

    def test_aut01_the_first_and_every_fifth_after_it(self):
        self.assertEqual([bool(row["check_needed"]) for row in self.six()], [True, False, False, False, False, True])
        self.assertEqual([line["lines"]["Second check"] for line in self.tool.jobs.lines(kind=ALONE)], ["Needed", "Not needed", "Not needed", "Not needed", "Not needed", "Needed"])

    def test_aut05_right_or_wrong_with_a_kind(self):
        first, other = self.six()[0], self.messages.all()[1]
        self.refused("Only the Customer Services team leader", self.messages.second_check, first["row"], *HEAD, "Right")
        self.refused("Choose what was wrong", self.messages.second_check, first["row"], *LEADER, "Wrong", "Something else")
        self.refused("already done", self.messages.second_check, other["row"], *LEADER, "Right")
        self.messages.second_check(first["row"], *LEADER, "Wrong", "Wrong words")
        self.refused("already done", self.messages.second_check, first["row"], *LEADER, "Right")
        line, = self.tool.jobs.lines(kind=SECOND_CHECK)
        self.assertEqual((line["job"], line["lines"]["Result"], line["lines"]["Kind"]), ("ADM-2", "Wrong", "Wrong words"))
        self.assertEqual(len(KINDS_OF_WRONG), 9)

    def test_a_second_check_is_late_after_two_working_days(self):
        self.enter(PR02)
        for day, late in ((6, 0), (7, 1)):
            self.move(2027, 1, day, 10)
            self.assertEqual([days for _, days in self.messages.to_check()], [late])

    def test_rec03_eight_lines_and_five_facts(self):
        number, payment = self.approved(PR02)
        self.payments.sent(payment, "payments")
        lines = self.tool.jobs.lines(kind=ALONE)
        self.assertEqual(len(lines), 2)
        for line, kind in zip(lines, ("N1", "N4")):
            self.assertEqual(list(line["lines"]), ["Tool", "When", "What the AI did", "For which client or item", "From what", "Which fixed checks were true", "Second check", "Undone"])
            self.assertEqual((line["job"], line["made_by"], line["model"], line["rules_version"]), ("ADM-2", "Fixed rule", None, VERSION))
            self.assertIn(kind, line["lines"]["What the AI did"])
        self.assertEqual([line["number"] for line in self.tool.jobs.lines()], list(range(1, len(self.tool.jobs.lines()) + 1)))

    def test_no_line_of_the_list_says_that_a_request_is_on_hold(self):
        self.enter(PR18)
        self.enter(PR18, amount=None)
        self.assertNotIn("hold", str([line["lines"] for line in self.tool.jobs.lines()]).lower())
        self.assertEqual(len(self.tool.jobs.lines()), 1)


class MessagePagesTest(AppTest):
    def test_from_the_request_to_the_second_check(self):
        number = self.tool.requests.enter("service", **PR02)
        service, leader = self.sign_in("service"), self.sign_in("teamleader")
        page = words(service.get(f"/requests/{number}"))
        self.assertIn("Messages to the client", page)
        self.assertIn("We have your request", page)
        self.assertIn("within 3 working days", words(service.get("/messages/1")))
        self.assertIn("1 message needs a second check", words(leader.get("/")))
        done = words(leader.get("/done"))
        for part in ("Second check needed", "ADM-2", "Fixed rule", VERSION, "From what", "Undone", "No warning sign and no unchecked permission is open"):
            self.assertIn(part, done)
        self.assertEqual(service.post("/messages/1/check", data={"answer": "Right"}).status_code, 404)
        self.assertEqual(leader.post("/messages/1/check", data={"answer": "Wrong"}).status_code, 409)
        self.assertNotIn("<textarea", leader.get("/done").text)
        self.assertEqual(leader.post("/messages/1/check", data={"answer": "Wrong", "kind": "Wrong detail"}).status_code, 200)
        self.assertIn("Wrong: Wrong detail, by teamleader", words(leader.get("/done")))
        self.assertNotIn("second check", words(leader.get("/")))

    def test_a_message_that_waits(self):
        self.tool.switches.turn_off(MESSAGES, *LEADER)
        self.tool.requests.enter("service", **PR02)
        service = self.sign_in("service")
        self.assertIn("A message to Priya Nambiar waits for you", words(service.get("/")))
        self.assertIn("switched off", words(service.get("/messages/1")))
        service.post("/messages/1/sent")
        self.assertIn(BY_A_PERSON, words(service.get("/messages/1")))
        self.assertNotIn("A message to", words(service.get("/")))

    def test_who_may_see_it(self):
        self.tool.requests.enter("service", **PR02)
        for name, message, done in (("service", 200, 404), ("teamleader", 200, 200), ("headservice", 200, 200), ("payments", 200, 200), ("headcompliance", 404, 200), ("handler1", 404, 404), ("mlro", 200, 404), ("analyst", 403, 404)):
            browser = self.sign_in(name)
            self.assertEqual((name, browser.get("/messages/1").status_code, browser.get("/done").status_code), (name, message, done))
            self.assertEqual('href="/done"' in browser.get("/").text, done == 200, name)
        self.assertNotIn("/messages/1", self.sign_in("headcompliance").get("/done").text)

    def test_the_switches_on_the_page(self):
        leader = self.sign_in("teamleader")
        leader.post("/switches/turn", data={"switch": MESSAGES, "turn": "off"})
        self.assertIn("Automatic messages Off", words(leader.get("/done")))
        self.assertEqual(leader.post("/switches/turn", data={"switch": MESSAGES, "turn": "on"}).status_code, 409)
        leader.post("/switches/turn", data={"switch": MESSAGES, "turn": "on", "reason": "It was a test"})
        self.assertIn("Automatic messages On", words(leader.get("/done")))
        self.assertEqual(self.sign_in("payments").post("/switches/turn", data={"switch": MESSAGES, "turn": "off"}).status_code, 409)
        self.assertEqual(leader.post("/switches/turn", data={"switch": "All money that leaves", "turn": "off"}).status_code, 409)

    def test_what_was_suggested_is_below(self):
        self.tool.runs.release(1, *HOLLIS)
        self.assertIn("Monthly run for December 2026", words(self.sign_in("headcompliance").get("/done")).split("What was suggested")[1])


if __name__ == "__main__":
    unittest.main()
