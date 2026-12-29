"""The section "AML reviews": everyone sees that it is there, and only the AML team opens it. A stand-in takes the place of the AML part."""
import re
import unittest

from helpers import AppTest, aml_joined, words
from test_no_answer import NoAnswerPagesTest, NoAnswerTest, Silent
from test_payments import HOLLIS, LEADER, PR02, PR05, PR12, PaymentTest

from app import record_page
from app.payments import ON_HOLD, READY
from app.rules import text
from app.stand_in import NoAnswer

LOCKED = "AML information is not shown here. If you need it, phone the Money Laundering Reporting Officer on extension 4310."
SILENT = "One of our checks cannot be reached. Nothing is approved or sent until it is back."
TEAM = ("mlro", "senioraml", "amlanalyst")
CONCERN, NO_CONCERN = "FW2001", "FW1002"
ADDRESSES = ("/aml", "/aml/", f"/aml/clients/{CONCERN}", f"/aml/clients/{NO_CONCERN}", "/aml/clients/FW9999", f"/aml/record?find={CONCERN}", "/aml/tests/run", f"/aml/{CONCERN}/evidence/1/2", "/aml/../aml/" + CONCERN, f"/aml/a%0D%0Ab/{CONCERN}", "/aml//" + CONCERN)


class JoinedTest(AppTest):
    def setUp(self):
        aml_joined(self)
        super().setUp()

    def everyone_else(self):
        if not self.staff.are_set_up():
            self.set_up()
        return [name for name in self.passwords if name not in (*TEAM, "newbusiness", "headnewbusiness") and self.staff.get(name)]

    def answers(self, browser):
        """All that somebody without access gets, for each address and each way to ask."""
        got = [browser.request(way, address, follow_redirects=False) for address in ADDRESSES for way in ("GET", "POST", "PUT", "PATCH", "DELETE")]
        got += [browser.post(f"/aml/clients/{client}/decide", data={"client": client, "choice": "approve"}, follow_redirects=False) for client in (CONCERN, NO_CONCERN)]
        return {(one.status_code, one.text, tuple(sorted(one.headers.items()))) for one in got}


class LockedTest(JoinedTest):
    def test_everyone_sees_the_section_in_the_menu(self):
        names = self.everyone_else()
        self.assertGreaterEqual(set(names), {"service", "payments", "headcompliance", "dpo", "analyst", "marketing", "admin"})
        for name in (*names, "newbusiness", "headnewbusiness", *TEAM):
            self.assertEqual(self.sign_in(name).get("/").text.count('<a href="/aml">AML reviews</a>'), 1, name)

    def test_the_same_locked_page_for_every_address_client_and_state(self):
        """With and without a concern, with the AML part switched off or silent, and before the two tools are joined."""
        for name in self.everyone_else():
            with self.subTest(name):
                browser = self.sign_in(name)
                before = self.answers(browser)
                self.assertEqual(len(before), 1)
                (status, page, _), = before
                self.assertEqual(status, 403)
                self.assertTrue(words(page).endswith(f"AML reviews {LOCKED} Made-up company and data. Personal project."), words(page))
                self.tool.aml.stop(CONCERN)
                self.assertEqual(self.answers(browser), before)
                with Silent(self.folder / "aml-stand-in.sqlite"):
                    self.assertEqual(self.answers(browser), before)
                self.tool.aml.release(CONCERN)

    def test_new_business_gets_only_the_papers(self):
        """Every other address is locked, also one that tries to go around it."""
        browser = self.sign_in("newbusiness")
        for address in ("/aml", "/aml/papers", f"/aml/papers/{CONCERN}"):
            self.assertEqual(browser.get(address).status_code, 200, address)
        locked = [f"/aml/client/{CONCERN}", f"/aml/clients?find={CONCERN}", "/aml/record", f"/aml/papers/{CONCERN}/evidence", f"/aml/papers%2F..%2Fclient%2F{CONCERN}", "/aml/papersx", "/aml//client", "/aml/papers/%0A"]
        answers = [browser.get(address) for address in locked]
        self.assertEqual({(one.status_code, one.text) for one in answers}, {(403, answers[0].text)})
        self.assertIn(LOCKED, words(answers[0]))

    def test_the_head_of_new_business_gets_only_the_calls(self):
        browser = self.sign_in("headnewbusiness")
        for address in ("/aml", "/aml/calls", f"/aml/calls/{CONCERN}"):
            self.assertEqual(browser.get(address).status_code, 200, address)
        locked = [f"/aml/client/{CONCERN}", "/aml/papers", f"/aml/papers/{CONCERN}", "/aml/record", f"/aml/calls/{CONCERN}/evidence", f"/aml/calls%2F..%2Fclient%2F{CONCERN}", "/aml/callsx", "/aml/calls/%0A"]
        answers = [browser.get(address) for address in locked]
        self.assertEqual({(one.status_code, one.text) for one in answers}, {(403, answers[0].text)})
        self.assertIn(LOCKED, words(answers[0]))
        self.assertEqual(self.sign_in("newbusiness").get("/aml/calls").status_code, 403)

    def test_the_question_never_reaches_the_aml_part(self):
        self.tool.aml = None  # whoever asks it now fails
        browser = self.sign_in("service")
        self.assertEqual({status for status, *_ in self.answers(browser)}, {403})

    def test_without_signing_in_there_is_only_the_sign_in_page(self):
        self.set_up()
        browser = self.browser()
        self.assertEqual({(browser.get(address, follow_redirects=False).status_code, browser.get(address, follow_redirects=False).headers["location"]) for address in ADDRESSES}, {(303, "/sign-in")})

    def test_a_new_job_and_a_closed_account_count_at_once(self):
        browser = self.sign_in("amlanalyst")
        self.assertEqual(browser.get("/aml").status_code, 200)
        self.change_the_account("amlanalyst", job="Complaint handler")
        self.assertIn(LOCKED, words(browser.get(f"/aml/clients/{CONCERN}")))
        self.change_the_account("amlanalyst", status="Closed")
        self.assertEqual(browser.get("/aml", follow_redirects=False).headers["location"], "/sign-in")

    def change_the_account(self, name, **new):
        import sqlite3
        from contextlib import closing
        (column, value), = new.items()
        with closing(sqlite3.connect(self.folder / "accounts.sqlite")) as db, db:
            db.execute(f"UPDATE accounts SET {column} = ? WHERE name = ?", [value, name])

    def test_the_record_never_names_the_client(self):
        """Not for somebody without access, and also not for the AML team, whose own record has it."""
        for name in ("service", "mlro"):
            browser = self.sign_in(name)
            before = len(self.tool.record.entries())
            for address in ADDRESSES:
                browser.get(address)
            new = self.tool.record.entries()[before:]
            self.assertNotIn("FW", str([(row["about"], row["details"]) for row in new]))
            self.assertEqual({row["details"] for row in new}, {"AML reviews"} if name == "mlro" else set())
        self.assertEqual([row for row in record_page.shown(self.tool.record) if "AML" in row["details"]], [])


class TeamTest(JoinedTest):
    def test_the_three_roles_open_it(self):
        for name in TEAM:
            browser = self.sign_in(name)
            page = browser.get("/aml")
            self.assertEqual(page.status_code, 200)
            self.assertNotIn(LOCKED, words(page))

    def test_the_team_sees_that_the_aml_part_is_silent(self):
        browser = self.sign_in("mlro")
        with Silent(self.folder / "aml-stand-in.sqlite"):
            page = browser.get("/aml")
        self.assertIn("The AML part cannot be reached", words(page))

    def test_the_page_stops_names_the_source(self):
        """The MLRO can only release the stop that was set by hand."""
        self.tool.aml.stop(CONCERN)
        self.tool.stops.set(NO_CONCERN, "mlro", True, False)
        page = self.sign_in("mlro").get("/stops").text
        line = next(row for row in page.split("<tr>") if CONCERN in row)
        self.assertIn("AML reviews", words(line))
        self.assertNotIn("Release", line)
        self.assertIn("Release", next(row for row in page.split("<tr>") if NO_CONCERN in row))
        self.assertEqual(self.sign_in("payments").get("/stops").status_code, 404)

    def test_others_see_the_same_as_for_a_stop_by_hand(self):
        number = self.tool.requests.enter("service", **PR02)
        def pages():
            return [re.sub(r"\d+ entries", "", words(self.sign_in(name).get(address))).split("Entry When")[0] for name in ("service", "payments", "headcompliance") for address in ("/", f"/requests/{number}", "/requests", "/accounts/AC2001-1", "/record")]
        self.tool.aml.stop(CONCERN)
        by_the_part = pages()
        self.tool.aml.release(CONCERN)
        self.tool.stops.set(CONCERN, "mlro", True, False)
        self.assertEqual(pages(), by_the_part)


class TwoSourcesTest(PaymentTest):
    def setUp(self):
        aml_joined(self)
        super().setUp()

    def by_hand(self, stopped):
        self.tool.stops.set(CONCERN, "mlro", stopped, False)

    def test_it_leaves_the_payments_list_at_once(self):
        number, payment = self.approved(PR02)
        self.assertEqual(self.on_list(), {payment: READY})
        self.tool.aml.stop(CONCERN)
        self.assertEqual(self.on_list(), {payment: ON_HOLD})
        self.refused("On hold. Reason not shown.", self.payments.sent, payment, "payments")
        self.tool.aml.release(CONCERN)
        self.assertEqual(self.on_list(), {payment: READY})

    def test_either_source_is_enough_and_none_lifts_the_other(self):
        stopped = self.tool.stops.is_stopped
        for first, second in ((self.tool.aml.stop, self.by_hand), (self.by_hand, self.tool.aml.stop)):
            first(CONCERN) if first == self.tool.aml.stop else first(True)
            self.assertTrue(stopped(CONCERN))
            second(CONCERN) if second == self.tool.aml.stop else second(True)
            self.tool.aml.release(CONCERN)
            self.assertTrue(stopped(CONCERN))
            self.tool.aml.stop(CONCERN)
            self.by_hand(False)
            self.assertTrue(stopped(CONCERN))
            self.tool.aml.release(CONCERN)
            self.assertFalse(stopped(CONCERN))
        self.assertFalse(stopped(NO_CONCERN))

    def test_a_stop_of_the_aml_part_leaves_the_monthly_charge(self):
        """Only the MLRO can stop the charges too, by hand."""
        self.tool.aml.stop(CONCERN)
        self.assertEqual(self.tool.runs.frozen(), set())

    def test_nothing_of_it_is_saved_with_the_accounts(self):
        self.tool.aml.stop(CONCERN)
        self.enter(PR02)
        self.tool.run()
        self.assertEqual([row for row in self.tool.database.rows("SELECT * FROM stops") if row["client_id"] == CONCERN], [])
        self.assertEqual([row for row in self.tool.record.entries() if row["what"] == "Stop changed"], [])


class SilentTest(NoAnswerTest):
    """The same as for a silent CRM: nothing is approved, sent or charged for any client."""
    MESSAGE = SILENT

    def setUp(self):
        aml_joined(self)
        super().setUp()

    def silent(self, tool="aml"):
        return Silent(self.folder / f"{tool}-stand-in.sqlite")

    # What needs no answer about a stop goes on: the first message to every client, new accounts, the look for mistakes, and reading a text

    def test_a_text_waits_for_the_ai(self):
        pass

    def test_what_waited_goes_on_when_it_is_back(self):
        pass

    def test_no_message_goes_out_and_none_is_lost(self):
        """Every client gets N1, with a stop or without. All later messages wait."""
        with self.silent():
            numbers = [self.enter(PR02), self.enter(PR05)]
            self.by_hand(True)
            self.tool.run()
            self.assertEqual([(row["request"], row["kind"]) for row in self.tool.messages.all()], [(number, "N1") for number in numbers])

    def test_no_later_message_goes_out(self):
        """Only N1, and the message about money that was sent before."""
        with self.silent():
            number = self.enter(PR12)
            self.tool.run()
            self.assertEqual([row["kind"] for row in self.tool.messages.all(request=number)], ["N1"])
        self.tool.run()
        self.assertEqual([row["kind"] for row in self.tool.messages.all(request=number)], ["N1", "N3"])

    def test_the_prices_and_the_check_of_the_book_go_on(self):
        with self.silent():
            self.move(2027, 1, 5, 9)
        self.assertLessEqual({"Load the prices", "Check the money book"}, {row["job"] for row in self.tool.database.rows("SELECT * FROM jobs WHERE day = '2027-01-05'")})
        self.assertTrue(self.tool.checks.last()["money_may_move"])

    def by_hand(self, stopped):
        self.tool.stops.set(CONCERN, "mlro", stopped, False)

    def test_a_stop_by_hand_gives_no_other_answer(self):
        """Otherwise a client with a stop could be told from the others while the AML part is silent."""
        self.tool.stops.set(CONCERN, "mlro", True, False)
        with self.silent():
            for client in (CONCERN, NO_CONCERN):
                with self.assertRaisesRegex(NoAnswer, SILENT):
                    self.tool.stops.is_stopped(client)


class SilentPagesTest(NoAnswerPagesTest):
    MESSAGE = SILENT

    def setUp(self):
        aml_joined(self)
        super().setUp()

    def silent(self):
        return Silent(self.folder / "aml-stand-in.sqlite")

    def test_a_new_request_is_not_lost_in_silence(self):
        """It is saved without asking about a stop, and the page says so, so nobody types it again."""
        before = len(self.tool.requests.all())
        with self.silent():
            answer = self.sign_in("service").post("/requests/new", data={"client": "FW2001", "asker": "Priya Nambiar", "how": "phone", "amount": "2500", "words": "2500 from the ISA"})
        number = self.tool.requests.all()[-1]["number"]
        self.assertIn(f"{self.MESSAGE} Request {number} is saved.", words(answer))
        self.assertEqual(len(self.tool.requests.all()), before + 1)

    def test_the_account_pages_do_not_differ(self):
        """FW1010 was on hold in our old record already."""
        browser = self.sign_in("service")
        before = [browser.get(address).text for address in ("/accounts/AC1010-1", "/accounts/AC1002-1")]
        with self.silent():
            self.assertEqual({browser.get(address).status_code for address in ("/accounts/AC1010-1", "/accounts/AC1002-1")}, {200})
            self.assertEqual(words(browser.get("/accounts/AC1002-1")), words(before[1]))
            self.assertEqual(words(browser.get("/accounts/AC1010-1")), words(before[0]))


class NotJoinedTest(AppTest):
    """The setting is "off" until the joined test has passed. Then the tool works as in version 1."""
    def test_the_section_is_there_and_locked(self):
        self.assertIn(LOCKED, words(self.sign_in("service").get("/aml")))
        page = self.sign_in("mlro").get("/aml")
        self.assertEqual(page.status_code, 200)
        self.assertIn(text("aml_not_joined", self.now), words(page))


if __name__ == "__main__":
    unittest.main()
